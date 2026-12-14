"""
Final Sign-Off Verification Suite covering:
1. All three access states (A: Guest, B: Steam-only & Discord OAuth-only, C: Verified ASRT Discord Member)
   across all 5 simulator directory routes, search, profile, statistics, homepage, Sim Shepherds, and no-store caching.
2. Immediate membership revocation, stale/expired verification fail-closed, missing timestamp fail-closed,
   and Discord unlink fail-closed across existing sessions.
3. Distinct linked Discord driver identities (Add Friend / Chat targets), unsupported destination fallback,
   and zero private Discord ID/username leaks to Guests or unverified users.
4. Strict local dev owner-session security guards (disabled by default, production fail-fast + 404,
   loopback-only enforcement, ordinary user privilege-escalation block 403, zero default prod credentials).
5. Complete ASRT.co PIT SHOP Hidden -> Published -> Hidden visibility cycle with data & Owner preview preservation.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import delete, select

from app.core.config import Settings
from app.core.database import AsyncSessionLocal
from app.core.security import create_access_token
from app.main import app
from app.models.cms import BrandSettings
from app.models.drivers import DriverProfile, DriverSimulatorProfile
from app.models.marketplace import AffiliateClickEvent, CanonicalProduct, Retailer, RetailerOffer
from app.models.users import ApiServiceToken, User


def _async_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )


async def _create_driver_fixture(
    *,
    slug: str,
    racing_name: str,
    steam_id_64: str,
    discord_user_id: str | None = None,
    discord_username: str | None = None,
    discord_linked: bool = False,
    discord_server_member_verified: bool = False,
    verified_at_offset_hours: int = 0,
    is_featured: bool = False,
    is_sim_shepherd: bool = False,
    sims: list[tuple[str, list[str]]] | None = None,
) -> tuple[User, DriverProfile, str]:
    now = datetime.now(timezone.utc)
    verified_at = (
        now - timedelta(hours=verified_at_offset_hours)
        if discord_server_member_verified
        else None
    )
    async with AsyncSessionLocal() as db:
        u = User(display_name=racing_name, role="driver", is_active=True)
        db.add(u)
        await db.flush()
        d = DriverProfile(
            user_id=u.id,
            slug=slug,
            racing_name=racing_name,
            is_public=True,
            is_featured=is_featured,
            is_sim_shepherd=is_sim_shepherd,
            profile_display_consent=True,
            show_stats_publicly=True,
            stats_display_consent=True,
            onboarding_status="completed",
            approval_status="approved",
            steam_id_64=steam_id_64,
            steam_verified_at=now,
            steam_import_source="steam_web_api",
            discord_user_id=discord_user_id,
            share_discord_with_members=True,
            discord_username=discord_username,
            discord_linked_at=now if discord_linked else None,
            discord_server_member_verified=discord_server_member_verified,
            discord_server_verified_at=verified_at,
        )
        db.add(d)
        await db.flush()
        for sim_key, tags in (sims or []):
            db.add(
                DriverSimulatorProfile(
                    driver_id=d.id,
                    simulator=sim_key,
                    verification_status="provider_verified",
                    verification_source="Steam Web API",
                    ownership_detected=True,
                    lifetime_minutes=2400,
                    recent_2w_minutes=180,
                    last_played_at=now,
                    activity_tags_json=tags,
                )
            )
        await db.commit()
        await db.refresh(u)
        await db.refresh(d)
        return u, d, create_access_token(subject=u.id, role=u.role)


async def _cleanup_drivers(user_ids: list[str], driver_ids: list[str], token_ids: list[str] | None = None) -> None:
    async with AsyncSessionLocal() as db:
        if driver_ids:
            await db.execute(delete(DriverSimulatorProfile).where(DriverSimulatorProfile.driver_id.in_(driver_ids)))
            await db.execute(delete(DriverProfile).where(DriverProfile.id.in_(driver_ids)))
        if token_ids:
            await db.execute(delete(ApiServiceToken).where(ApiServiceToken.id.in_(token_ids)))
        if user_ids:
            await db.execute(delete(User).where(User.id.in_(user_ids)))
        await db.commit()


async def _create_owner_and_arc_token(client: httpx.AsyncClient) -> tuple[str, dict[str, str], str, dict[str, str]]:
    async with AsyncSessionLocal() as db:
        owner = User(
            email="signoff-owner@asrt.local",
            display_name="Signoff Owner",
            role="owner",
            is_active=True,
        )
        db.add(owner)
        await db.commit()
        await db.refresh(owner)
        owner_id = owner.id
        owner_hdr = {"Authorization": f"Bearer {create_access_token(subject=owner.id, role='owner')}"}

    r_tok = await client.post(
        "/api/v1/integrations/admin/service-tokens",
        headers=owner_hdr,
        json={"name": "ARC Signoff Bot", "service_type": "arc_bot", "scopes": ["drivers:verify"]},
    )
    assert r_tok.status_code == 201, r_tok.text
    tok_json = r_tok.json()
    arc_hdr = {"Authorization": f"Bearer {tok_json['raw_token']}"}
    return owner_id, owner_hdr, tok_json["id"], arc_hdr


@pytest.mark.asyncio
async def test_signoff_three_state_all_five_sim_routes_caching_and_stale_revocation():
    u_target, drv_target, _ = await _create_driver_fixture(
        slug="signoff-grid-target",
        racing_name="Signoff Target Driver",
        steam_id_64="76561198000500001",
        discord_user_id="101010101010101010",
        discord_username="signoff_target",
        discord_linked=True,
        discord_server_member_verified=True,
        is_featured=True,
        is_sim_shepherd=True,
        sims=[("acc", []), ("lmu", []), ("iracing", []), ("ac", ["no_hesi"])],
    )
    u_b1, drv_b1, tok_b1 = await _create_driver_fixture(
        slug="signoff-state-b1",
        racing_name="State B1 Steam Only",
        steam_id_64="76561198000500002",
        discord_linked=False,
        discord_server_member_verified=False,
    )
    u_b2, drv_b2, tok_b2 = await _create_driver_fixture(
        slug="signoff-state-b2",
        racing_name="State B2 OAuth Only",
        steam_id_64="76561198000500003",
        discord_user_id="202020202020202020",
        discord_username="state_b2_oauth",
        discord_linked=True,
        discord_server_member_verified=False,
    )

    hdr_b1 = {"Authorization": f"Bearer {tok_b1}"}
    hdr_b2 = {"Authorization": f"Bearer {tok_b2}"}
    all_five_sims = ("acc", "lmu", "iracing", "ac", "no_hesi")
    owner_id: str | None = None
    arc_tok_id: str | None = None

    try:
        async with _async_client() as client:
            owner_id, _, arc_tok_id, arc_hdr = await _create_owner_and_arc_token(client)

            # ---- STATE A (Guest) ----
            r_dir_a = await client.get("/api/v1/public/drivers/directories")
            assert r_dir_a.status_code == 401
            assert "no-store" in r_dir_a.headers.get("cache-control", "")
            assert "Cookie" in r_dir_a.headers.get("vary", "")

            for sim in all_five_sims:
                r_sim_a = await client.get(f"/api/v1/public/drivers?simulator={sim}")
                assert r_sim_a.status_code == 401, f"Guest must get 401 on simulator={sim}"

            assert (await client.get("/api/v1/public/drivers?q=Signoff")).status_code == 401
            assert (await client.get(f"/api/v1/public/drivers/{drv_target.slug}")).status_code == 401

            # Homepage & Sim Shepherds allowed for Guests, with member playtime & Discord IDs strictly scrubbed
            r_home_a = await client.get("/api/v1/public/home")
            assert r_home_a.status_code == 200
            assert "no-store" in r_home_a.headers.get("cache-control", "")
            for card in r_home_a.json()["featured_drivers"] + r_home_a.json()["featured_sim_shepherds"]:
                assert card["discord_user_id"] is None
                assert card["discord_username"] is None
                for s in card["simulators"]:
                    assert s["lifetime_minutes"] is None
                    assert s["recent_2w_minutes"] is None
                    assert s["last_played_at"] is None

            r_ss_a = await client.get("/api/v1/public/sim-shepherds")
            assert r_ss_a.status_code == 200
            assert "no-store" in r_ss_a.headers.get("cache-control", "")
            for card in r_ss_a.json():
                assert card["discord_user_id"] is None
                assert card["discord_username"] is None

            # ---- STATE B (B1 Steam-only & B2 Discord OAuth linked only) ----
            for label, hdr, own_slug in (("B1", hdr_b1, drv_b1.slug), ("B2", hdr_b2, drv_b2.slug)):
                r_me = await client.get("/api/v1/auth/me", headers=hdr)
                assert r_me.status_code == 200
                assert r_me.json()["access_state"] == "steam_only", label
                assert "no-store" in r_me.headers.get("cache-control", "")

                # Allowed own Driver Portal & own profile
                assert (await client.get("/api/v1/driver/dashboard", headers=hdr)).status_code == 200
                assert (await client.get(f"/api/v1/public/drivers/{own_slug}", headers=hdr)).status_code == 200

                # Denied all 5 simulator directories, search, and other drivers' profiles
                r_dirs = await client.get("/api/v1/public/drivers/directories", headers=hdr)
                assert r_dirs.status_code == 403, label
                assert r_dirs.json()["detail"]["code"] == "discord_membership_required"
                for sim in all_five_sims:
                    r_sim = await client.get(f"/api/v1/public/drivers?simulator={sim}", headers=hdr)
                    assert r_sim.status_code == 403, f"{label} must get 403 on simulator={sim}"
                assert (await client.get("/api/v1/public/drivers?q=Signoff", headers=hdr)).status_code == 403
                assert (
                    await client.get(f"/api/v1/public/drivers/{drv_target.slug}", headers=hdr)
                ).status_code == 403

            # ---- Promote B2 -> STATE C via authorised ARC integration ----
            r_ver = await client.post(
                "/api/v1/integrations/arc/discord-membership",
                headers=arc_hdr,
                json={"discord_user_id": "202020202020202020", "is_server_member": True},
            )
            assert r_ver.status_code == 200
            assert r_ver.json()["discord_server_member_verified"] is True

            # State C can access all 5 simulator directories, search, and other drivers' profiles
            assert (await client.get("/api/v1/auth/me", headers=hdr_b2)).json()["access_state"] == "verified_member"
            r_dirs_c = await client.get("/api/v1/public/drivers/directories", headers=hdr_b2)
            assert r_dirs_c.status_code == 200
            assert "no-store" in r_dirs_c.headers.get("cache-control", "")
            counts = {d["key"]: d["eligible_driver_count"] for d in r_dirs_c.json()["directories"]}
            for sim in all_five_sims:
                assert counts[sim] >= 1, f"Expected >=1 eligible driver in {sim}"
                r_sim_c = await client.get(f"/api/v1/public/drivers?simulator={sim}", headers=hdr_b2)
                assert r_sim_c.status_code == 200
                assert any(row["slug"] == drv_target.slug for row in r_sim_c.json())

            r_prof_c = await client.get(f"/api/v1/public/drivers/{drv_target.slug}", headers=hdr_b2)
            assert r_prof_c.status_code == 200
            assert r_prof_c.json()["driver"]["discord_user_id"] == "101010101010101010"

            # ---- REVOCATION TEST 1: ARC revokes membership -> EXISTING session immediately denied ----
            r_rev = await client.post(
                "/api/v1/integrations/arc/discord-membership",
                headers=arc_hdr,
                json={"discord_user_id": "202020202020202020", "is_server_member": False},
            )
            assert r_rev.status_code == 200
            assert (await client.get("/api/v1/auth/me", headers=hdr_b2)).json()["access_state"] == "steam_only"
            assert (await client.get("/api/v1/public/drivers/directories", headers=hdr_b2)).status_code == 403
            assert (await client.get("/api/v1/public/drivers?simulator=acc", headers=hdr_b2)).status_code == 403
            assert (await client.get(f"/api/v1/public/drivers/{drv_target.slug}", headers=hdr_b2)).status_code == 403

            # ---- REVOCATION TEST 2: Stale verification timestamp (> TTL) FAILS CLOSED ----
            async with AsyncSessionLocal() as db:
                row = (await db.execute(select(DriverProfile).where(DriverProfile.id == drv_b2.id))).scalar_one()
                row.discord_server_member_verified = True
                row.discord_server_verified_at = datetime.now(timezone.utc) - timedelta(hours=200)
                await db.commit()

            r_me_stale = await client.get("/api/v1/auth/me", headers=hdr_b2)
            assert r_me_stale.json()["access_state"] == "steam_only"
            assert r_me_stale.json()["discord_verification_stale"] is True
            assert r_me_stale.json()["driver"]["discord_server_member_verified"] is False
            r_dirs_stale = await client.get("/api/v1/public/drivers/directories", headers=hdr_b2)
            assert r_dirs_stale.status_code == 403
            assert r_dirs_stale.json()["detail"]["discord_verification_stale"] is True

            # ---- REVOCATION TEST 3: Missing verification timestamp FAILS CLOSED ----
            async with AsyncSessionLocal() as db:
                row = (await db.execute(select(DriverProfile).where(DriverProfile.id == drv_b2.id))).scalar_one()
                row.discord_server_member_verified = True
                row.discord_server_verified_at = None
                await db.commit()

            assert (await client.get("/api/v1/public/drivers/directories", headers=hdr_b2)).status_code == 403

            # ---- REVOCATION TEST 4: Unlinking Discord immediately revokes State C access ----
            r_rever = await client.post(
                "/api/v1/integrations/arc/discord-membership",
                headers=arc_hdr,
                json={"discord_user_id": "202020202020202020", "is_server_member": True},
            )
            assert r_rever.status_code == 200
            assert (await client.get("/api/v1/public/drivers/directories", headers=hdr_b2)).status_code == 200

            r_unlink = await client.post("/api/v1/driver/connected-accounts/discord/unlink", headers=hdr_b2)
            assert r_unlink.status_code == 200
            assert (await client.get("/api/v1/auth/me", headers=hdr_b2)).json()["access_state"] == "steam_only"
            assert (await client.get("/api/v1/public/drivers/directories", headers=hdr_b2)).status_code == 403
    finally:
        user_ids = [u_target.id, u_b1.id, u_b2.id] + ([owner_id] if owner_id else [])
        await _cleanup_drivers(
            user_ids,
            [drv_target.id, drv_b1.id, drv_b2.id],
            [arc_tok_id] if arc_tok_id else None,
        )


@pytest.mark.asyncio
async def test_signoff_discord_distinct_identities_and_no_guest_privacy_leak():
    u_alpha, drv_alpha, tok_alpha = await _create_driver_fixture(
        slug="discord-alpha",
        racing_name="Alpha Discord Racer",
        steam_id_64="76561198000600001",
        discord_user_id="111222333444555666",
        discord_username="alpha_sim",
        discord_linked=True,
        discord_server_member_verified=True,
        is_featured=True,
        is_sim_shepherd=True,
        sims=[("acc", [])],
    )
    u_beta, drv_beta, _ = await _create_driver_fixture(
        slug="discord-beta",
        racing_name="Beta Discord Racer",
        steam_id_64="76561198000600002",
        discord_user_id="222333444555666777",
        discord_username="beta_sim",
        discord_linked=True,
        discord_server_member_verified=True,
        sims=[("acc", [])],
    )
    u_unsup, drv_unsupported, _ = await _create_driver_fixture(
        slug="discord-unsupported",
        racing_name="Unsupported Discord Racer",
        steam_id_64="76561198000600003",
        discord_user_id="not-a-snowflake",
        discord_username="legacy_handle_only",
        discord_linked=False,
        discord_server_member_verified=False,
        sims=[("acc", [])],
    )
    u_unver, drv_unver, tok_unverified = await _create_driver_fixture(
        slug="discord-unverified-viewer",
        racing_name="Unverified Viewer",
        steam_id_64="76561198000600004",
        discord_linked=False,
        discord_server_member_verified=False,
    )

    hdr_c = {"Authorization": f"Bearer {tok_alpha}"}
    hdr_b = {"Authorization": f"Bearer {tok_unverified}"}

    try:
        async with _async_client() as client:
            p_alpha = (await client.get(f"/api/v1/public/drivers/{drv_alpha.slug}", headers=hdr_c)).json()["driver"]
            p_beta = (await client.get(f"/api/v1/public/drivers/{drv_beta.slug}", headers=hdr_c)).json()["driver"]
            p_unsup = (
                await client.get(f"/api/v1/public/drivers/{drv_unsupported.slug}", headers=hdr_c)
            ).json()["driver"]

            assert p_alpha["discord_user_id"] == "111222333444555666"
            assert p_alpha["discord_username"] == "alpha_sim"
            assert p_alpha["discord_profile_url"] == "https://discord.com/users/111222333444555666"

            assert p_beta["discord_user_id"] == "222333444555666777"
            assert p_beta["discord_username"] == "beta_sim"
            assert p_beta["discord_profile_url"] == "https://discord.com/users/222333444555666777"
            assert p_alpha["discord_profile_url"] != p_beta["discord_profile_url"]

            # Unsupported destination NEVER emits a broken discord.com/users/not-a-snowflake link
            assert p_unsup["discord_profile_url"] is None
            assert p_unsup["discord_username"] == "legacy_handle_only"

            # Guest & State B get ZERO private Discord IDs or handles anywhere
            home_guest = (await client.get("/api/v1/public/home")).json()
            ss_guest = (await client.get("/api/v1/public/sim-shepherds")).json()
            for card in home_guest["featured_drivers"] + home_guest["featured_sim_shepherds"] + ss_guest:
                assert card["discord_user_id"] is None
                assert card["discord_username"] is None

            assert (await client.get(f"/api/v1/public/drivers/{drv_beta.slug}")).status_code == 401
            assert (await client.get(f"/api/v1/public/drivers/{drv_beta.slug}", headers=hdr_b)).status_code == 403
    finally:
        await _cleanup_drivers(
            [u_alpha.id, u_beta.id, u_unsup.id, u_unver.id],
            [drv_alpha.id, drv_beta.id, drv_unsupported.id, drv_unver.id],
        )


@pytest.mark.asyncio
async def test_signoff_local_dev_owner_session_strict_security_guards():
    # 1. Confirm zero default production owner credentials and helper disabled by default
    default_cfg = Settings(_env_file=None)
    assert default_cfg.enable_local_dev_auth_helpers is False
    assert default_cfg.bootstrap_owner_email == ""
    assert default_cfg.bootstrap_owner_password == ""

    # 2. Confirm production startup FAILS FAST if ENABLE_LOCAL_DEV_AUTH_HELPERS=true
    unsafe_prod = Settings(
        _env_file=None,
        asrt_env="production",
        database_url="postgresql+asyncpg://asrt:StrongProdPass99!@localhost:5432/asrt",
        database_url_sync="postgresql+psycopg://asrt:StrongProdPass99!@localhost:5432/asrt",
        jwt_secret_key="a" * 48,
        cors_origins="https://asrt.co",
        enable_local_dev_auth_helpers=True,
    )
    with pytest.raises(RuntimeError, match="ENABLE_LOCAL_DEV_AUTH_HELPERS"):
        unsafe_prod.validate_production_readiness()

    u_drv, drv_obj, drv_token = await _create_driver_fixture(
        slug="ordinary-driver-guard",
        racing_name="Ordinary Driver",
        steam_id_64="76561198000700001",
    )
    created_dev_owner_id: str | None = None

    try:
        async with _async_client() as client:
            # 3. Disabled by default -> HTTP 404 & capabilities reports false
            disabled_cfg = Settings(_env_file=None, asrt_env="development", enable_local_dev_auth_helpers=False)
            with patch("app.api.v1.auth.get_settings", return_value=disabled_cfg):
                caps = (await client.get("/api/v1/auth/capabilities")).json()
                assert caps["local_dev_auth_helpers_enabled"] is False
                assert (await client.post("/api/v1/auth/dev/simulated-owner-session")).status_code == 404
                assert (
                    await client.post(
                        "/api/v1/auth/dev/simulated-driver-session",
                        json={"racing_name": "Blocked", "steam_id_suffix": "123456"},
                    )
                ).status_code == 404

            # 4. Production environment ALWAYS returns 404 even if flag were forced true
            prod_cfg = Settings(_env_file=None, asrt_env="production", enable_local_dev_auth_helpers=True)
            with patch("app.api.v1.auth.get_settings", return_value=prod_cfg):
                assert (await client.get("/api/v1/auth/capabilities")).json()["local_dev_auth_helpers_enabled"] is False
                assert (await client.post("/api/v1/auth/dev/simulated-owner-session")).status_code == 404

            # 5. Explicitly enabled local dev -> blocks remote X-Forwarded-For (403) & ordinary user escalation (403)
            enabled_local_cfg = Settings(_env_file=None, asrt_env="development", enable_local_dev_auth_helpers=True)
            with patch("app.api.v1.auth.get_settings", return_value=enabled_local_cfg):
                assert (await client.get("/api/v1/auth/capabilities")).json()["local_dev_auth_helpers_enabled"] is True

                r_remote = await client.post(
                    "/api/v1/auth/dev/simulated-owner-session",
                    headers={"X-Forwarded-For": "203.0.113.42"},
                )
                assert r_remote.status_code == 403

                r_esc = await client.post(
                    "/api/v1/auth/dev/simulated-owner-session",
                    headers={"Authorization": f"Bearer {drv_token}"},
                )
                assert r_esc.status_code == 403

                r_ok = await client.post("/api/v1/auth/dev/simulated-owner-session")
                assert r_ok.status_code == 200
                assert r_ok.json()["simulated_local_owner"] is True
                assert r_ok.json()["role"] == "owner"
                created_dev_owner_id = r_ok.json()["user_id"]
    finally:
        user_ids = [u_drv.id] + ([created_dev_owner_id] if created_dev_owner_id else [])
        await _cleanup_drivers(user_ids, [drv_obj.id])


@pytest.mark.asyncio
async def test_signoff_pit_shop_full_hidden_published_hidden_cycle():
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        owner = User(
            email="pitshop-cycle-owner@asrt.local",
            display_name="PitShop Owner",
            role="owner",
            is_active=True,
        )
        db.add(owner)
        await db.flush()

        ret = Retailer(
            slug="cycle-india-sim",
            name="Cycle India Sim Gear",
            website_url="https://cycle-india-sim.example.in",
            country_code="IN",
            affiliate_status="approved",
            is_active=True,
            is_test_data=False,
        )
        db.add(ret)
        await db.flush()

        prod = CanonicalProduct(
            slug="moza-r9-v2-cycle",
            brand="MOZA",
            name="MOZA R9 V2 Direct Drive Wheelbase",
            model="R9 V2",
            category="wheelbase",
            canonical_key="moza::r9-v2::wheelbase::cycle",
            is_published=True,
            is_test_data=False,
        )
        db.add(prod)
        await db.flush()

        offer = RetailerOffer(
            retailer_id=ret.id,
            canonical_product_id=prod.id,
            external_product_id="MOZA-R9-V2-01",
            retailer_title="MOZA R9 V2 Direct Drive Base",
            price_inr=42999,
            mrp_inr=46999,
            currency="INR",
            availability_status="in_stock",
            retailer_product_url="https://cycle-india-sim.example.in/moza-r9-v2",
            offer_status="published",
            is_affiliate_approved=True,
            last_synced_at=now,
        )
        db.add(offer)
        await db.commit()
        await db.refresh(owner)
        await db.refresh(ret)
        await db.refresh(prod)
        await db.refresh(offer)
        owner_id = owner.id
        ret_id = ret.id
        prod_id = prod.id
        offer_id = offer.id
        owner_hdr = {"Authorization": f"Bearer {create_access_token(subject=owner.id, role='owner')}"}

    try:
        async with _async_client() as client:
            # ---- CYCLE STEP 1: HIDDEN ----
            r_hide1 = await client.patch(
                "/api/v1/cms/admin/brand",
                headers=owner_hdr,
                json={"pit_shop_public_enabled": False},
            )
            assert r_hide1.status_code == 200
            assert r_hide1.json()["pit_shop_public_enabled"] is False

            assert (await client.get("/api/v1/public/pit-stop/products")).status_code == 403
            assert (await client.get("/api/v1/public/pit-stop/products/moza-r9-v2-cycle")).status_code == 403
            assert (await client.get("/api/v1/public/pit-stop/retailers")).status_code == 403
            assert (
                await client.get(f"/api/v1/public/pit-stop/go/{offer_id}", follow_redirects=False)
            ).status_code == 403
            assert (await client.get("/api/v1/public/pit-stop")).status_code == 403

            home_h1 = (await client.get("/api/v1/public/home")).json()
            assert all(s["section_type"] != "pit_stop_preview" for s in home_h1["page"]["sections"])
            assert all(n["href"] not in ("/pit-shop", "/pit-stop") for n in home_h1["navigation"])
            cfg_h1 = (await client.get("/api/v1/cms/site-config")).json()
            assert cfg_h1["brand"]["pit_shop_public_enabled"] is False
            assert all(n["href"] not in ("/pit-shop", "/pit-stop") for n in cfg_h1["navigation"])

            r_prev1 = await client.get("/api/v1/public/pit-stop/products", headers=owner_hdr)
            assert r_prev1.status_code == 200
            assert r_prev1.json()["admin_preview_hidden"] is True
            assert any(p["slug"] == "moza-r9-v2-cycle" for p in r_prev1.json()["products"])

            # ---- CYCLE STEP 2: PUBLISHED ----
            r_pub = await client.patch(
                "/api/v1/cms/admin/brand",
                headers=owner_hdr,
                json={"pit_shop_public_enabled": True},
            )
            assert r_pub.status_code == 200
            assert r_pub.json()["pit_shop_public_enabled"] is True

            r_prod_pub = await client.get("/api/v1/public/pit-stop/products")
            assert r_prod_pub.status_code == 200
            assert any(p["slug"] == "moza-r9-v2-cycle" for p in r_prod_pub.json()["products"])
            assert (await client.get("/api/v1/public/pit-stop/products/moza-r9-v2-cycle")).status_code == 200
            assert (await client.get("/api/v1/public/pit-stop/retailers")).status_code == 200
            r_go = await client.get(f"/api/v1/public/pit-stop/go/{offer_id}", follow_redirects=False)
            assert r_go.status_code == 302
            assert "cycle-india-sim.example.in/moza-r9-v2" in r_go.headers["location"]

            home_pub = (await client.get("/api/v1/public/home")).json()
            assert any(s["section_type"] == "pit_stop_preview" for s in home_pub["page"]["sections"])

            # ---- CYCLE STEP 3: HIDDEN AGAIN ----
            r_hide2 = await client.patch(
                "/api/v1/cms/admin/brand",
                headers=owner_hdr,
                json={"pit_shop_public_enabled": False},
            )
            assert r_hide2.status_code == 200
            assert r_hide2.json()["pit_shop_public_enabled"] is False

            assert (await client.get("/api/v1/public/pit-stop/products")).status_code == 403
            assert (await client.get("/api/v1/public/pit-stop/products/moza-r9-v2-cycle")).status_code == 403
            assert (await client.get("/api/v1/public/pit-stop/retailers")).status_code == 403
            assert (
                await client.get(f"/api/v1/public/pit-stop/go/{offer_id}", follow_redirects=False)
            ).status_code == 403

            r_prev2 = await client.get("/api/v1/public/pit-stop/products", headers=owner_hdr)
            assert r_prev2.status_code == 200
            assert r_prev2.json()["admin_preview_hidden"] is True
            assert any(p["slug"] == "moza-r9-v2-cycle" for p in r_prev2.json()["products"])
    finally:
        async with AsyncSessionLocal() as db:
            brand = (
                await db.execute(select(BrandSettings).where(BrandSettings.singleton_key == "primary"))
            ).scalar_one_or_none()
            if brand is not None:
                brand.pit_shop_public_enabled = True
            await db.execute(delete(AffiliateClickEvent).where(AffiliateClickEvent.offer_id == offer_id))
            await db.execute(delete(RetailerOffer).where(RetailerOffer.id == offer_id))
            await db.execute(delete(CanonicalProduct).where(CanonicalProduct.id == prod_id))
            await db.execute(delete(Retailer).where(Retailer.id == ret_id))
            await db.execute(delete(User).where(User.id == owner_id))
            await db.commit()
