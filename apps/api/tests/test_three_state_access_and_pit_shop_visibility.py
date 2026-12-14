"""
Automated Acceptance Tests for:
1. Strict Three-State Access Policy:
   - STATE A (Guest): blocked (401) from all 5 simulator directories, driver search & member profiles;
     zero member stats or Discord IDs leaked on /public/home or /public/sim-shepherds.
   - STATE B (Steam Authenticated, Discord Membership Unverified — including OAuth-linked only!):
     allowed own Driver Portal & own profile, blocked (403) from all 5 directories & other drivers.
   - STATE C (Steam Authenticated + ARC Verified ASRT Discord Server Member):
     allowed eligible directories & profiles.
   - Revoked Discord membership immediately revokes directory access (403).
2. ASRT.co PIT SHOP Global Visibility (Hidden vs Published):
   - Hidden blocks all public marketplace APIs (403), removes homepage preview & nav/site-config links,
     retains Owner preview (200 + admin_preview_hidden=True) and preserves all stored data.
   - Published immediately restores public access & redirects.
   - Non-owners cannot toggle global visibility (403).
3. Official ASRT Discord Invite URL Validation:
   - Rejects invalid URLs (400), accepts valid official Discord invites & surfaces them centrally.
"""

from datetime import datetime, timezone
import json

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, update

from app.core.database import AsyncSessionLocal
from app.core.security import create_access_token
from app.main import app
from app.models.drivers import DriverProfile, DriverSimulatorProfile
from app.models.marketplace import CanonicalProduct, Retailer
from app.models.users import User


@pytest.mark.asyncio
async def test_three_state_access_model_and_membership_revocation():
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        owner = User(display_name="Policy Owner", role="owner", is_active=True)
        u_target = User(display_name="Verified Target Racer", role="driver", is_active=True)
        u_steam_only = User(display_name="Steam Only Racer", role="driver", is_active=True)
        u_oauth_only = User(display_name="OAuth Linked Only", role="driver", is_active=True)
        db.add_all([owner, u_target, u_steam_only, u_oauth_only])
        await db.flush()

        drv_target = DriverProfile(
            user_id=u_target.id,
            slug="access-target-racer",
            racing_name="Verified Target Racer",
            real_name="Members Only",
            show_real_name_publicly=True,
            is_public=True,
            is_featured=True,
            is_sim_shepherd=True,
            profile_display_consent=True,
            show_stats_publicly=True,
            stats_display_consent=True,
            onboarding_status="completed",
            approval_status="approved",
            steam_id_64="76561198000099001",
            steam_verified_at=now,
            discord_user_id="999000111222333444",
            share_discord_with_members=True,
            discord_username="target_racer",
            discord_linked_at=now,
            discord_server_member_verified=True,
            discord_server_verified_at=now,
        )
        drv_steam = DriverProfile(
            user_id=u_steam_only.id,
            slug="access-steam-only",
            racing_name="Steam Only Racer",
            is_public=True,
            profile_display_consent=True,
            onboarding_status="completed",
            approval_status="approved",
            steam_id_64="76561198000099002",
            steam_verified_at=now,
            discord_server_member_verified=False,
        )
        # Linked Discord via OAuth, but ASRT server membership NOT verified!
        drv_oauth = DriverProfile(
            user_id=u_oauth_only.id,
            slug="access-oauth-only",
            racing_name="OAuth Linked Only",
            is_public=True,
            profile_display_consent=True,
            onboarding_status="completed",
            approval_status="approved",
            steam_id_64="76561198000099003",
            steam_verified_at=now,
            discord_user_id="888000111222333444",
            discord_username="oauth_only_racer",
            discord_linked_at=now,
            discord_server_member_verified=False,
        )
        db.add_all([drv_target, drv_steam, drv_oauth])
        await db.flush()

        db.add(
            DriverSimulatorProfile(
                driver_id=drv_target.id,
                simulator="acc",
                verification_status="provider_verified",
                ownership_detected=True,
                lifetime_minutes=3600,
                sync_status="synced",
            )
        )
        await db.commit()

        tok_owner = create_access_token(subject=owner.id, role="owner")
        tok_steam = create_access_token(subject=u_steam_only.id, role="driver")
        tok_oauth = create_access_token(subject=u_oauth_only.id, role="driver")

    hdr_owner = {"Authorization": f"Bearer {tok_owner}"}
    hdr_steam = {"Authorization": f"Bearer {tok_steam}"}
    hdr_oauth = {"Authorization": f"Bearer {tok_oauth}"}

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # --- STATE A: GUEST ---
            me_guest = (await client.get("/api/v1/auth/me")).json()
            assert me_guest["access_state"] == "guest"

            assert (await client.get("/api/v1/public/drivers/directories")).status_code == 401
            assert (await client.get("/api/v1/public/drivers")).status_code == 401
            assert (await client.get("/api/v1/public/drivers?q=Target")).status_code == 401
            for sim in ("acc", "lmu", "iracing", "ac", "no_hesi"):
                assert (await client.get(f"/api/v1/public/drivers?simulator={sim}")).status_code == 401
            assert (await client.get("/api/v1/public/drivers/access-target-racer")).status_code == 401

            # Public homepage & Sim Shepherds stay accessible, with member playtime & Discord IDs scrubbed!
            r_home = await client.get("/api/v1/public/home")
            assert r_home.status_code == 200
            for card in r_home.json()["featured_drivers"]:
                assert card["discord_user_id"] is None
                for s in card["simulators"]:
                    assert s["lifetime_minutes"] is None
            r_ss = await client.get("/api/v1/public/sim-shepherds")
            assert r_ss.status_code == 200
            for card in r_ss.json():
                assert card["discord_user_id"] is None
                for s in card["simulators"]:
                    assert s["lifetime_minutes"] is None

            # Staff previews never inherit opted-in member fields.
            preview = await client.get("/api/v1/public/drivers/access-target-racer", headers=hdr_owner)
            assert preview.status_code == 200
            profile = preview.json()["driver"]
            assert profile["real_name"] is None and profile["discord_user_id"] is None
            assert profile["simulators"][0]["lifetime_minutes"] is None
            assert profile["asrt_participation"]["hidden"]

            # --- STATE B: STEAM ONLY (no Discord link) ---
            me_steam = (await client.get("/api/v1/auth/me", headers=hdr_steam)).json()
            assert me_steam["access_state"] == "steam_only"
            # Own Driver Portal & own profile work
            assert (await client.get("/api/v1/driver/dashboard", headers=hdr_steam)).status_code == 200
            assert (
                await client.get("/api/v1/public/drivers/access-steam-only", headers=hdr_steam)
            ).status_code == 200
            # Directories & other drivers blocked (403)
            assert (
                await client.get("/api/v1/public/drivers/directories", headers=hdr_steam)
            ).status_code == 403
            assert (await client.get("/api/v1/public/drivers", headers=hdr_steam)).status_code == 403
            assert (
                await client.get("/api/v1/public/drivers/access-target-racer", headers=hdr_steam)
            ).status_code == 403

            # --- STATE B: DISCORD OAUTH LINKED, SERVER MEMBERSHIP UNVERIFIED ---
            me_oauth = (await client.get("/api/v1/auth/me", headers=hdr_oauth)).json()
            assert me_oauth["access_state"] == "steam_only"
            assert me_oauth["driver"]["discord_linked"] is True
            assert me_oauth["driver"]["discord_server_member_verified"] is False
            assert (
                await client.get("/api/v1/public/drivers/directories", headers=hdr_oauth)
            ).status_code == 403
            assert (
                await client.get("/api/v1/public/drivers?simulator=acc", headers=hdr_oauth)
            ).status_code == 403
            assert (
                await client.get("/api/v1/public/drivers/access-target-racer", headers=hdr_oauth)
            ).status_code == 403

            # --- STATE C: AUTHORISED ARC DISCORD SERVER MEMBERSHIP VERIFIED ---
            r_tok = await client.post(
                "/api/v1/integrations/admin/service-tokens",
                headers=hdr_owner,
                json={"name": "ARC Access Policy Test", "service_type": "arc_bot", "scopes": ["drivers:verify"]},
            )
            arc_hdr = {"Authorization": f"Bearer {r_tok.json()['raw_token']}"}
            assert (
                await client.post(
                    "/api/v1/integrations/arc/discord-membership",
                    headers=arc_hdr,
                    json={"discord_user_id": "888000111222333444", "is_server_member": True},
                )
            ).status_code == 200

            me_verified = (await client.get("/api/v1/auth/me", headers=hdr_oauth)).json()
            assert me_verified["access_state"] == "verified_member"

            r_dirs = await client.get("/api/v1/public/drivers/directories", headers=hdr_oauth)
            assert r_dirs.status_code == 200
            r_acc = await client.get("/api/v1/public/drivers?simulator=acc", headers=hdr_oauth)
            assert r_acc.status_code == 200
            assert any(d["slug"] == "access-target-racer" for d in r_acc.json())
            r_prof = await client.get("/api/v1/public/drivers/access-target-racer", headers=hdr_oauth)
            assert r_prof.status_code == 200
            assert r_prof.json()["driver"]["discord_user_id"] == "999000111222333444"

            # --- REVOKED DISCORD MEMBERSHIP IMMEDIATELY REMOVES ACCESS ---
            assert (
                await client.post(
                    "/api/v1/integrations/arc/discord-membership",
                    headers=arc_hdr,
                    json={"discord_user_id": "888000111222333444", "is_server_member": False},
                )
            ).status_code == 200

            me_revoked = (await client.get("/api/v1/auth/me", headers=hdr_oauth)).json()
            assert me_revoked["access_state"] == "steam_only"
            assert (
                await client.get("/api/v1/public/drivers/directories", headers=hdr_oauth)
            ).status_code == 403
            assert (
                await client.get("/api/v1/public/drivers/access-target-racer", headers=hdr_oauth)
            ).status_code == 403
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(
                delete(DriverProfile).where(
                    DriverProfile.slug.in_(
                        ["access-target-racer", "access-steam-only", "access-oauth-only"]
                    )
                )
            )
            await db.commit()


@pytest.mark.asyncio
async def test_pit_shop_global_hidden_published_visibility_and_discord_invite_validation():
    async with AsyncSessionLocal() as db:
        owner = User(display_name="Visibility Owner", role="owner", is_active=True)
        driver = User(display_name="Regular Visitor", role="driver", is_active=True)
        db.add_all([owner, driver])
        await db.commit()
        tok_owner = create_access_token(subject=owner.id, role="owner")
        tok_driver = create_access_token(subject=driver.id, role="driver")

    hdr_owner = {"Authorization": f"Bearer {tok_owner}"}
    hdr_driver = {"Authorization": f"Bearer {tok_driver}"}

    ret_slug = "visibility-test-retailer"
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        try:
            # 1. Non-owner cannot alter global settings (403)
            assert (
                await client.patch(
                    "/api/v1/cms/admin/brand",
                    headers=hdr_driver,
                    json={"pit_shop_public_enabled": False},
                )
            ).status_code == 403

            # 2. Discord invite URL validation: invalid rejected (400), valid accepted (200)
            assert (
                await client.patch(
                    "/api/v1/cms/admin/brand",
                    headers=hdr_owner,
                    json={"discord_invite_url": "https://example.com/not-discord"},
                )
            ).status_code == 400
            assert (
                await client.patch(
                    "/api/v1/cms/admin/brand",
                    headers=hdr_owner,
                    json={"discord_invite_url": "https://discord.gg/asrt-verified-test"},
                )
            ).status_code == 200
            assert (
                (await client.get("/api/v1/auth/me")).json()["discord_invite_url"]
                == "https://discord.gg/asrt-verified-test"
            )

            # 3. Create retailer & published product so we can prove hiding preserves data & leaks nothing
            ret = (
                await client.post(
                    "/api/v1/admin/pit-stop/retailers",
                    headers=hdr_owner,
                    json={
                        "name": "Visibility Test Retailer",
                        "slug": ret_slug,
                        "affiliate_status": "approved",
                        "is_active": True,
                    },
                )
            ).json()
            await client.post(
                f"/api/v1/admin/pit-stop/retailers/{ret['id']}/import",
                headers=hdr_owner,
                json={
                    "adapter_type": "json_feed",
                    "auto_publish": True,
                    "raw_content": json.dumps(
                        [
                            {
                                "external_product_id": "VIS-TEST-1",
                                "retailer_title": "Secret Hidden Wheelbase Test",
                                "brand": "VisBrand",
                                "model": "DD15",
                                "variant": "Standard",
                                "category": "wheelbase",
                                "price_inr": 75000,
                                "availability_status": "in_stock",
                                "retailer_product_url": "https://visretailer.in/dd15",
                            }
                        ]
                    ),
                },
            )
            pub_before = (await client.get("/api/v1/public/pit-stop/products")).json()
            prod = next(p for p in pub_before["products"] if p["brand"] == "VisBrand")
            offer_id = prod["offers"][0]["id"]
            stats_before = (await client.get("/api/v1/public/home")).json()["verified_stats"]
            assert stats_before["pit_shop_has_current_offers"] is True

            # 4. Owner sets Pit Shop to HIDDEN
            assert (
                await client.patch(
                    "/api/v1/cms/admin/brand",
                    headers=hdr_owner,
                    json={"pit_shop_public_enabled": False},
                )
            ).status_code == 200

            # Public status reports hidden with zero product data
            st_pub = (await client.get("/api/v1/public/pit-stop/status")).json()
            assert st_pub["pit_shop_public_enabled"] is False
            assert st_pub["can_admin_preview"] is False

            # ALL public marketplace APIs blocked (403) with ZERO leaked titles/retailers!
            for url in (
                "/api/v1/public/pit-stop/products",
                f"/api/v1/public/pit-stop/products/{prod['slug']}",
                "/api/v1/public/pit-stop/retailers",
                f"/api/v1/public/pit-stop/go/{offer_id}",
                "/api/v1/public/pit-stop",
            ):
                r = await client.get(url, follow_redirects=False)
                assert r.status_code == 403, f"Expected 403 for hidden Pit Shop on {url}, got {r.status_code}"
                assert "Secret Hidden Wheelbase Test" not in r.text
                assert "Visibility Test Retailer" not in r.text

            # Public homepage & site-config suppress Pit Shop sections, deals & nav links!
            home_hidden = (await client.get("/api/v1/public/home")).json()
            assert all(s["section_type"] != "pit_stop_preview" for s in home_hidden["page"]["sections"])
            assert all(n["href"] not in ("/pit-stop", "/pit-shop") for n in home_hidden["navigation"])
            assert home_hidden["featured_pit_stop_deals"] == []
            assert home_hidden["verified_stats"]["published_pit_stop_deals"] == 0
            assert home_hidden["verified_stats"]["pit_shop_has_current_offers"] is False

            cfg_hidden = (await client.get("/api/v1/cms/site-config")).json()
            assert all(n["href"] not in ("/pit-stop", "/pit-shop") for n in cfg_hidden["navigation"])

            # Owner retains preview access AND all stored data remains intact!
            owner_prev = await client.get("/api/v1/public/pit-stop/products", headers=hdr_owner)
            assert owner_prev.status_code == 200
            assert owner_prev.json()["admin_preview_hidden"] is True
            assert any(p["brand"] == "VisBrand" for p in owner_prev.json()["products"])
            assert "VisBrand" in owner_prev.json()["available_brands"]

            # 5. Owner sets Pit Shop back to PUBLISHED -> public access & data immediately restored!
            assert (
                await client.patch(
                    "/api/v1/cms/admin/brand",
                    headers=hdr_owner,
                    json={"pit_shop_public_enabled": True, "discord_invite_url": ""},
                )
            ).status_code == 200

            pub_after = await client.get("/api/v1/public/pit-stop/products")
            assert pub_after.status_code == 200
            assert any(p["brand"] == "VisBrand" for p in pub_after.json()["products"])
            go_after = await client.get(
                f"/api/v1/public/pit-stop/go/{offer_id}", follow_redirects=False
            )
            assert go_after.status_code == 302

            async with AsyncSessionLocal() as db:
                await db.execute(update(Retailer).where(Retailer.id == ret["id"]).values(is_test_data=True))
                await db.execute(
                    update(CanonicalProduct).where(CanonicalProduct.id == prod["id"]).values(is_test_data=True)
                )
                await db.commit()
            shop_url = "/api/v1/public/pit-stop"
            guest_catalog = (await client.get(f"{shop_url}/products?include_test=true")).json()
            assert all(item["id"] != prod["id"] for item in guest_catalog["products"])
            assert "VisBrand" not in guest_catalog["available_brands"]
            assert (await client.get(f"{shop_url}/products/{prod['slug']}?include_test=true")).status_code == 404
            assert (await client.get(f"{shop_url}/go/{offer_id}", follow_redirects=False)).status_code == 404
            guest_retailers = (await client.get(f"{shop_url}/retailers?include_test=true")).json()
            assert all(item["id"] != ret["id"] for item in guest_retailers)
            owner_catalog = (
                await client.get(f"{shop_url}/products?include_test=true", headers=hdr_owner)
            ).json()
            assert any(item["id"] == prod["id"] for item in owner_catalog["products"])
            assert "VisBrand" in owner_catalog["available_brands"]
            owner_redirect = await client.get(f"{shop_url}/go/{offer_id}", headers=hdr_owner, follow_redirects=False)
            assert owner_redirect.status_code == 302
        finally:
            await client.patch(
                "/api/v1/cms/admin/brand",
                headers=hdr_owner,
                json={"pit_shop_public_enabled": True, "discord_invite_url": ""},
            )
            async with AsyncSessionLocal() as db:
                await db.execute(delete(Retailer).where(Retailer.slug == ret_slug))
                await db.execute(delete(CanonicalProduct).where(CanonicalProduct.brand == "VisBrand"))
                await db.commit()
