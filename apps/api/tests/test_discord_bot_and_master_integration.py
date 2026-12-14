"""
Master Integration Tests for Official Discord Bot, Role Mapping Guards,
ARC Join/Leave/Rejoin Events, Canonical Invite, and Active Members Count.
"""

from datetime import datetime, timezone
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import delete, select

from app.core.config import Settings
from app.core.database import AsyncSessionLocal
from app.core.security import create_access_token
from app.main import app
from app.models.cms import BrandSettings
from app.models.drivers import DriverProfile
from app.models.integrations import DiscordRoleMapping
from app.models.users import ApiServiceToken, User
from app.services.discord_bot import (
    check_discord_invite_status,
    verify_driver_membership_and_sync_roles,
    verify_guild_and_bot_health,
)
from app.services.seed import CANONICAL_ASRT_DISCORD_INVITE


def _async_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )


@pytest.mark.asyncio
async def test_canonical_discord_invite_and_honest_invite_checker():
    assert CANONICAL_ASRT_DISCORD_INVITE == "https://discord.gg/PqNvPMYnZ"

    # Mock official Discord Invite API response (valid, non-expiring)
    def ok_handler(request: httpx.Request) -> httpx.Response:
        if "/invites/PqNvPMYnZ" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "code": "PqNvPMYnZ",
                    "expires_at": None,
                    "approximate_member_count": 42,
                    "guild": {"id": "123456789012345678", "name": "ASRT Official"},
                },
            )
        return httpx.Response(404, json={"message": "Unknown Invite"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as mock_http:
        res_ok = await check_discord_invite_status(CANONICAL_ASRT_DISCORD_INVITE, client=mock_http)
        assert res_ok["valid"] is True
        assert res_ok["format_valid"] is True
        assert res_ok["guild_name"] == "ASRT Official"
        assert res_ok["expiry_status"] == "no_expiration_reported"

        res_404 = await check_discord_invite_status("https://discord.gg/ExpiredCode99", client=mock_http)
        assert res_404["valid"] is False
        assert res_404["expiry_status"] == "expired_or_revoked"

        res_bad = await check_discord_invite_status("https://evil.example.com/nope", client=mock_http)
        assert res_bad["format_valid"] is False
        assert res_bad["valid"] is False


@pytest.mark.asyncio
async def test_discord_bot_guild_verification_role_hierarchy_duplicates_and_staff_block():
    now = datetime.now(timezone.utc)
    bot_cfg = Settings(
        _env_file=None,
        discord_bot_token="mock_bot_token_never_real",
        discord_guild_id="900000000000000001",
    )

    assigned_calls: list[str] = []
    member_present = True
    member_roles = ["700000000000000001"]  # Already holds asrt_member -> MUST prevent duplicate PUT!

    def discord_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/users/@me"):
            return httpx.Response(200, json={"id": "800000000000000001", "username": "ASRT_ARC_Bot"})
        if url.endswith("/guilds/900000000000000001"):
            return httpx.Response(
                200,
                json={
                    "id": "900000000000000001",
                    "name": "ASRT Official Server",
                    "roles": [
                        {"id": "700000000000000099", "name": "ARC Bot", "position": 10, "permissions": "0"},
                        {"id": "700000000000000001", "name": "ASRT Member", "position": 2, "permissions": "0"},
                        {"id": "700000000000000002", "name": "Driver", "position": 3, "permissions": "0"},
                        # Role with ADMINISTRATOR bit (0x8) must be blocked even if mapped!
                        {"id": "700000000000000003", "name": "Sneaky Admin", "position": 4, "permissions": "8"},
                        # Role above bot hierarchy (position 15 >= 10) must be skipped!
                        {"id": "700000000000000004", "name": "High Role", "position": 15, "permissions": "0"},
                    ],
                },
            )
        if url.endswith("/guilds/900000000000000001/roles"):
            return httpx.Response(
                200,
                json=[
                    {"id": "700000000000000001", "name": "ASRT Member", "position": 2, "permissions": "0"},
                    {"id": "700000000000000002", "name": "Driver", "position": 3, "permissions": "0"},
                    {"id": "700000000000000003", "name": "Sneaky Admin", "position": 4, "permissions": "8"},
                    {"id": "700000000000000004", "name": "High Role", "position": 15, "permissions": "0"},
                ],
            )
        if url.endswith("/guilds/900000000000000001/members/800000000000000001"):
            return httpx.Response(200, json={"roles": ["700000000000000099"]})
        if "/members/600000000000000001/roles/" in url and request.method == "PUT":
            rid = url.rsplit("/", 1)[-1]
            assigned_calls.append(rid)
            return httpx.Response(204)
        if url.endswith("/guilds/900000000000000001/members/600000000000000001"):
            if not member_present:
                return httpx.Response(404, json={"message": "Unknown Member"})
            return httpx.Response(200, json={"user": {"id": "600000000000000001"}, "roles": list(member_roles)})
        return httpx.Response(404)

    async with AsyncSessionLocal() as db:
        owner = User(email="disc-bot-owner@asrt.local", display_name="Owner", role="owner", is_active=True)
        u_drv = User(display_name="Discord Bot Racer", role="driver", is_active=True)
        db.add_all([owner, u_drv])
        await db.flush()
        drv = DriverProfile(
            user_id=u_drv.id,
            slug="discord-bot-racer",
            racing_name="Discord Bot Racer",
            is_public=True,
            profile_display_consent=True,
            onboarding_status="completed",
            approval_status="approved",
            steam_id_64="76561198000910001",
            steam_verified_at=now,
            discord_user_id="600000000000000001",
            discord_username="bot_racer",
            discord_linked_at=now,
            discord_server_member_verified=False,
        )
        db.add(drv)
        await db.commit()
        await db.refresh(owner)
        await db.refresh(drv)
        owner_id, u_drv_id, drv_id = owner.id, u_drv.id, drv.id
        owner_hdr = {"Authorization": f"Bearer {create_access_token(subject=owner.id, role='owner')}"}
        driver_hdr = {"Authorization": f"Bearer {create_access_token(subject=u_drv_id, role='driver')}"}

    try:
        async with _async_client() as client:
            # 1. Admin Role Mapping API: staff_only roles (moderator/administrator) MUST reject auto-assign (400)!
            st_res = await client.get("/api/v1/integrations/admin/discord/status", headers=owner_hdr)
            assert st_res.status_code == 200
            roles_by_key = {r["role_key"]: r for r in st_res.json()["role_mappings"]}
            assert "asrt_member" in roles_by_key
            assert "administrator" in roles_by_key
            assert "moderator" in roles_by_key

            r_bad_admin = await client.patch(
                f"/api/v1/integrations/admin/discord/roles/{roles_by_key['administrator']['id']}",
                headers=owner_hdr,
                json={"assignment_mode": "automatic", "auto_assign_on_verify": True},
            )
            assert r_bad_admin.status_code == 400

            r_bad_mod = await client.patch(
                f"/api/v1/integrations/admin/discord/roles/{roles_by_key['moderator']['id']}",
                headers=owner_hdr,
                json={"auto_assign_on_verify": True},
            )
            assert r_bad_mod.status_code == 400

            # Configure automatic roles: asrt_member (already held) & driver (should be assigned once)
            assert (
                await client.patch(
                    f"/api/v1/integrations/admin/discord/roles/{roles_by_key['asrt_member']['id']}",
                    headers=owner_hdr,
                    json={"discord_role_id": "700000000000000001"},
                )
            ).status_code == 200
            assert (
                await client.patch(
                    f"/api/v1/integrations/admin/discord/roles/{roles_by_key['driver']['id']}",
                    headers=owner_hdr,
                    json={"discord_role_id": "700000000000000002"},
                )
            ).status_code == 200

            # 2. Verify Guild Health + Bot Role Hierarchy via mocked official Discord Bot API
            with patch("app.services.discord_bot.get_settings", return_value=bot_cfg):
                async with httpx.AsyncClient(transport=httpx.MockTransport(discord_handler)) as mock_http:
                    async with AsyncSessionLocal() as db:
                        health = await verify_guild_and_bot_health(db, client=mock_http)
                        assert health["status"] == "healthy"
                        assert health["guild_name"] == "ASRT Official Server"
                        assert health["bot_top_role_position"] == 10

                        drv_row = (
                            await db.execute(select(DriverProfile).where(DriverProfile.id == drv_id))
                        ).scalar_one()
                        res_sync = await verify_driver_membership_and_sync_roles(
                            db, drv_row, client=mock_http
                        )
                        assert res_sync["status"] == "verified"
                        assert res_sync["is_server_member"] is True
                        # Assigned ONLY 'driver' (700...002), skipped 'asrt_member' (already_assigned -> no duplicate!)
                        assert res_sync["roles_assigned"] == ["driver"]
                        assert assigned_calls == ["700000000000000002"]
                        assert any(
                            s["role_key"] == "asrt_member" and s["reason"] == "already_assigned"
                            for s in res_sync["roles_skipped"]
                        )

                        # Confirm Active Members count on /public/home now counts this genuine verified member!
                        home_after = (await client.get("/api/v1/public/home")).json()
                        assert home_after["verified_stats"]["verified_active_members"] >= 1

                        # 3. User leaves server (404) -> FAILS CLOSED & revokes immediately!
                        member_present = False
                        res_left = await verify_driver_membership_and_sync_roles(
                            db, drv_row, client=mock_http
                        )
                        assert res_left["status"] == "not_in_server"
                        assert res_left["is_server_member"] is False
                        await db.refresh(drv_row)
                        assert drv_row.discord_server_member_verified is False

            # 4. The companion's membership event contract and its effect on the website session.
            token_url = "/api/v1/integrations/admin/service-tokens"
            r_tok = await client.post(
                token_url,
                headers=owner_hdr,
                json={"name": "ARC Event Bot", "service_type": "arc_bot", "scopes": ["drivers:verify"]},
            )
            assert r_tok.status_code == 201
            arc_hdr = {"Authorization": f"Bearer {r_tok.json()['raw_token']}"}
            read_token = await client.post(
                token_url,
                headers=owner_hdr,
                json={"name": "ARC Event Feed Reader", "service_type": "arc_bot", "scopes": ["events:read"]},
            )
            assert read_token.status_code == 201
            read_hdr = {"Authorization": f"Bearer {read_token.json()['raw_token']}"}

            arc_event_url = "/api/v1/integrations/arc/discord-event"
            linked_member = {
                "event_type": "member_join",
                "guild_id": "900000000000000001",
                "discord_user_id": "600000000000000001",
                "discord_username": "bot_racer",
                "role_ids": ["700000000000000001"],
            }

            with patch("app.core.config.get_settings", return_value=bot_cfg):
                r_wrong_guild = await client.post(
                    arc_event_url,
                    headers=arc_hdr,
                    json={**linked_member, "guild_id": "999999999999999999"},
                )
                assert r_wrong_guild.status_code == 403

                wrong_scope = await client.post(arc_event_url, headers=read_hdr, json=linked_member)
                assert wrong_scope.status_code == 403
                assert (await client.get("/api/v1/auth/me", headers=driver_hdr)).json()["access_state"] == "steam_only"

                unmatched = await client.post(
                    arc_event_url,
                    headers=arc_hdr,
                    json={**linked_member, "discord_user_id": "600000000000000902"},
                )
                assert unmatched.status_code == 200
                assert unmatched.json() == {
                    "processed": True,
                    "matched_driver": False,
                    "event_type": "member_join",
                }

                # Discord's join callback is used both for newcomers and returning members.
                for event_type, verified in (
                    ("member_join", True),
                    ("member_leave", False),
                    ("member_join", True),
                    ("member_rejoin", True),
                ):
                    response = await client.post(
                        arc_event_url, headers=arc_hdr, json={**linked_member, "event_type": event_type}
                    )
                    assert response.status_code == 200
                    assert response.json()["matched_driver"] is True
                    assert response.json()["discord_server_member_verified"] is verified
                    assert bool(response.json()["verified_at"]) is verified

                    expected = "verified_member" if verified else "steam_only"
                    session = await client.get("/api/v1/auth/me", headers=driver_hdr)
                    assert session.json()["access_state"] == expected
                    friends = await client.get("/api/v1/social/friends", headers=driver_hdr)
                    assert friends.status_code == (200 if verified else 403)
    finally:
        async with AsyncSessionLocal() as db:
            # Reset test role IDs cleanly
            for rkey in ("asrt_member", "driver"):
                row = (
                    await db.execute(select(DiscordRoleMapping).where(DiscordRoleMapping.role_key == rkey))
                ).scalar_one_or_none()
                if row:
                    row.discord_role_id = ""
            await db.execute(
                delete(ApiServiceToken).where(ApiServiceToken.name.in_(["ARC Event Bot", "ARC Event Feed Reader"]))
            )
            await db.execute(delete(DriverProfile).where(DriverProfile.id == drv_id))
            await db.execute(delete(User).where(User.id.in_([owner_id, u_drv_id])))
            await db.commit()


@pytest.mark.asyncio
async def test_discord_community_stats_and_sim_shepherds_sync():
    """
    Verifies:
    1. Live Discord community stats distinguish total server members vs online presence and fail
       honestly with available=False (never invented counts) when unreachable.
    2. Sim Shepherds Discord roster sync promotes approved drivers holding the configured Sim Shepherd
       role ID, removes drivers whose role was revoked, and fails closed when unconfigured.
    """
    from types import SimpleNamespace
    from app.services.discord_bot import (
        clear_discord_community_stats_cache,
        fetch_discord_community_stats,
        sync_sim_shepherds_from_discord,
    )

    now = datetime.now(timezone.utc)
    clear_discord_community_stats_cache()

    async with AsyncSessionLocal() as db:
        u = User(display_name="SS Sync Driver", role="driver", is_active=True)
        db.add(u)
        await db.flush()
        drv = DriverProfile(
            user_id=u.id,
            slug="ss-sync-driver",
            racing_name="SS Sync Driver",
            steam_id_64="76561198000999888",
            steam_verified_at=now,
            discord_user_id="600000000000000099",
            discord_username="ss_sync_racer",
            discord_linked_at=now,
            approval_status="approved",
            is_public=True,
            is_sim_shepherd=False,
        )
        db.add(drv)
        ss_role = (
            await db.execute(
                select(DiscordRoleMapping).where(DiscordRoleMapping.role_key == "sim_shepherd")
            )
        ).scalar_one()
        orig_role_id = ss_role.discord_role_id
        ss_role.discord_role_id = "700000000000000077"
        await db.commit()
        u_id, drv_id = u.id, drv.id

    has_ss_role = True
    is_guild_member = True
    bot_unavailable = False

    def mock_discord(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if "/guilds/900000000000000001" in path and path.endswith("/900000000000000001"):
            return httpx.Response(
                200,
                json={
                    "id": "900000000000000001",
                    "name": "ASRT Official",
                    "approximate_member_count": 142,
                    "approximate_presence_count": 29,
                },
            )
        if "/members/600000000000000099" in path:
            if bot_unavailable:
                return httpx.Response(503)
            if not is_guild_member:
                return httpx.Response(404)
            return httpx.Response(
                200,
                json={"user": {"id": "600000000000000099"}, "roles": ["700000000000000077"] if has_ss_role else []},
            )
        return httpx.Response(503, json={"message": "unavailable"})

    bot_cfg = SimpleNamespace(
        discord_bot_token="fake-bot-token",
        discord_guild_id="900000000000000001",
        discord_application_id="123",
    )

    try:
        with patch("app.services.discord_bot.get_settings", return_value=bot_cfg):
            async with httpx.AsyncClient(transport=httpx.MockTransport(mock_discord)) as mock_http:
                async with AsyncSessionLocal() as db:
                    stats = await fetch_discord_community_stats(
                        db, force_refresh=True, client=mock_http
                    )
                    assert stats["available"] is True
                    assert stats["total_members"] == 142
                    assert stats["online_members"] == 29
                    assert stats["source"] == "discord_bot_guild_api"

                    res_promote = await sync_sim_shepherds_from_discord(db, client=mock_http)
                    assert res_promote["status"] == "synced"
                    assert res_promote["promoted"] == 1
                    drv_row = (
                        await db.execute(select(DriverProfile).where(DriverProfile.id == drv_id))
                    ).scalar_one()
                    assert drv_row.is_sim_shepherd is True
                    assert drv_row.discord_server_member_verified is True
                    assert drv_row.discord_server_verified_at is not None

                    has_ss_role = False
                    res_remove = await sync_sim_shepherds_from_discord(db, client=mock_http)
                    assert res_remove["removed"] == 1
                    await db.refresh(drv_row)
                    assert drv_row.is_sim_shepherd is False
                    assert drv_row.discord_server_member_verified is True

                    bot_unavailable = True
                    await sync_sim_shepherds_from_discord(db, client=mock_http)
                    await db.refresh(drv_row)
                    assert drv_row.discord_server_member_verified is False
                    assert drv_row.discord_membership_issue == "unavailable"
                    bot_unavailable = False
                    is_guild_member = False
                    res_left = await sync_sim_shepherds_from_discord(db, client=mock_http)
                    assert res_left["status"] == "synced"
                    await db.refresh(drv_row)
                    assert drv_row.discord_server_member_verified is False
                    assert drv_row.discord_server_verified_at is None

        # Verify honest unavailable response when Discord cannot be reached (zero invented numbers!)
        def failing_discord(req: httpx.Request) -> httpx.Response:
            return httpx.Response(503, json={"message": "down"})

        with patch("app.services.discord_bot.get_settings", return_value=bot_cfg):
            async with httpx.AsyncClient(transport=httpx.MockTransport(failing_discord)) as fail_http:
                async with AsyncSessionLocal() as db:
                    stats_down = await fetch_discord_community_stats(
                        db, force_refresh=True, client=fail_http
                    )
                    assert stats_down["available"] is False
                    assert stats_down["total_members"] is None
                    assert stats_down["online_members"] is None
    finally:
        clear_discord_community_stats_cache()
        async with AsyncSessionLocal() as db:
            ss_role = (
                await db.execute(
                    select(DiscordRoleMapping).where(DiscordRoleMapping.role_key == "sim_shepherd")
                )
            ).scalar_one_or_none()
            if ss_role:
                ss_role.discord_role_id = orig_role_id
            await db.execute(delete(DriverProfile).where(DriverProfile.id == drv_id))
            await db.execute(delete(User).where(User.id == u_id))
            await db.commit()
