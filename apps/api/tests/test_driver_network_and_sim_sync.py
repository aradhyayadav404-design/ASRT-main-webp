from datetime import datetime, timezone
import json

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.core.security import create_access_token
from app.main import app
from app.models.drivers import DriverProfile, DriverSimulatorProfile
from app.models.users import User
from app.services.sim_sync import sync_driver_steam_simulators


async def _create_driver(
    *,
    racing_name: str,
    slug: str,
    steam_id_64: str,
    is_public: bool = True,
    show_stats_publicly: bool = True,
) -> tuple[User, DriverProfile, str]:
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        u = User(display_name=racing_name, role="driver", is_active=True)
        db.add(u)
        await db.flush()
        d = DriverProfile(
            user_id=u.id,
            slug=slug,
            racing_name=racing_name,
            is_public=is_public,
            profile_display_consent=True,
            show_stats_publicly=show_stats_publicly,
            stats_display_consent=show_stats_publicly,
            onboarding_status="completed",
            approval_status="approved",
            steam_id_64=steam_id_64,
            steam_verified_at=now,
            steam_import_source="steam_web_api",
            discord_user_id=f"880000{steam_id_64[-12:]}",
            discord_username=f"{slug}_disc",
            discord_linked_at=now,
            discord_server_member_verified=True,
            discord_server_verified_at=now,
        )
        db.add(d)
        await db.commit()
        await db.refresh(u)
        await db.refresh(d)
        token = create_access_token(subject=u.id, role=u.role)
        return u, d, token


def _mock_steam_client(games_by_steamid: dict[str, dict | int]) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-webapi-key"] == "test-steam-web-api-key"
        assert "key" not in request.url.params
        steamid = request.url.params.get("steamid", "")
        entry = games_by_steamid.get(steamid, {"response": {}})
        if isinstance(entry, int):
            return httpx.Response(entry, text="Steam API Error")
        return httpx.Response(200, json=entry)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_driver_network_multi_sim_reflection_privacy_no_hesi_and_directories(monkeypatch):
    # Configure a test-only Steam Web API key so mocked transport executes cleanly
    monkeypatch.setenv("STEAM_WEB_API_KEY", "test-steam-web-api-key")
    get_settings.cache_clear()

    try:
        _, drv_acc, tok_acc = await _create_driver(
            racing_name="ACC Specialist", slug="acc-spec-01", steam_id_64="76561198000001001"
        )
        _, drv_ac, tok_ac = await _create_driver(
            racing_name="AC NoHesi Driver", slug="ac-nohesi-02", steam_id_64="76561198000001002"
        )
        _, drv_multi, _ = await _create_driver(
            racing_name="Multi Sim Racer", slug="multi-sim-03", steam_id_64="76561198000001003"
        )
        _, drv_trio, _ = await _create_driver(
            racing_name="Endurance Trio", slug="trio-sim-04", steam_id_64="76561198000001004"
        )
        _, drv_private, _ = await _create_driver(
            racing_name="Private Steam Racer", slug="private-steam-05", steam_id_64="76561198000001005"
        )
        _, drv_err, _ = await _create_driver(
            racing_name="Steam Outage Racer", slug="outage-steam-06", steam_id_64="76561198000001006"
        )
        _, drv_ir_verified, _ = await _create_driver(
            racing_name="Verified iRacer", slug="verified-iracer-07", steam_id_64="76561198000001007"
        )
        _, drv_ir_self, tok_ir_self = await _create_driver(
            racing_name="Self Declared iRacer", slug="self-iracer-08", steam_id_64="76561198000001008"
        )
        _, drv_hidden_stats, _ = await _create_driver(
            racing_name="Hidden Stats Racer",
            slug="hidden-stats-09",
            steam_id_64="76561198000001009",
            show_stats_publicly=False,
        )

        mock_client = _mock_steam_client(
            {
                # 1. ACC-only (1200 mins = 20h)
                "76561198000001001": {
                    "response": {
                        "game_count": 1,
                        "games": [
                            {"appid": 805550, "playtime_forever": 1200, "playtime_2weeks": 180}
                        ],
                    }
                },
                # 2. AC-only (600 mins = 10h)
                "76561198000001002": {
                    "response": {
                        "game_count": 1,
                        "games": [{"appid": 244210, "playtime_forever": 600, "playtime_2weeks": 60}],
                    }
                },
                # 3. LMU + ACC (independent hours)
                "76561198000001003": {
                    "response": {
                        "game_count": 2,
                        "games": [
                            {"appid": 805550, "playtime_forever": 3000},
                            {"appid": 2399420, "playtime_forever": 900},
                        ],
                    }
                },
                # 4. ACC + LMU + AC (all 3 independently)
                "76561198000001004": {
                    "response": {
                        "game_count": 3,
                        "games": [
                            {"appid": 805550, "playtime_forever": 1500},
                            {"appid": 2399420, "playtime_forever": 450},
                            {"appid": 244210, "playtime_forever": 2100},
                        ],
                    }
                },
                # 5. Private Steam Game Details -> empty response {}
                "76561198000001005": {"response": {}},
                # 6. Steam API 503 outage
                "76561198000001006": 503,
                # 7. Verified iRacing via Steam AppID 266410
                "76561198000001007": {
                    "response": {
                        "game_count": 1,
                        "games": [{"appid": 266410, "playtime_forever": 4200}],
                    }
                },
                # 8. Hidden public stats driver owns ACC
                "76561198000001009": {
                    "response": {
                        "game_count": 1,
                        "games": [{"appid": 805550, "playtime_forever": 5000}],
                    }
                },
            }
        )

        # Pre-seed an existing verified ACC entry for drv_err to ensure outages preserve it
        async with AsyncSessionLocal() as db:
            db.add(
                DriverSimulatorProfile(
                    driver_id=drv_err.id,
                    simulator="acc",
                    verification_status="provider_verified",
                    ownership_detected=True,
                    lifetime_minutes=888,
                    sync_status="synced",
                )
            )
            await db.commit()

        # Run syncs for all test drivers
        async with AsyncSessionLocal() as db:
            for d_obj in (
                drv_acc,
                drv_ac,
                drv_multi,
                drv_trio,
                drv_private,
                drv_err,
                drv_ir_verified,
                drv_hidden_stats,
            ):
                fresh = (
                    await db.execute(select(DriverProfile).where(DriverProfile.id == d_obj.id))
                ).scalar_one()
                await sync_driver_steam_simulators(
                    db,
                    fresh,
                    triggered_by="scheduled",
                    enforce_cooldown=False,
                    http_client=mock_client,
                )

            # Verify duplicate prevention: syncing drv_acc a second time does not duplicate rows
            fresh_acc = (
                await db.execute(select(DriverProfile).where(DriverProfile.id == drv_acc.id))
            ).scalar_one()
            await sync_driver_steam_simulators(
                db,
                fresh_acc,
                triggered_by="scheduled",
                enforce_cooldown=False,
                http_client=mock_client,
            )
            acc_sims = (
                await db.execute(
                    select(DriverSimulatorProfile).where(
                        DriverSimulatorProfile.driver_id == drv_acc.id
                    )
                )
            ).scalars().all()
            assert len(acc_sims) == 1
            assert acc_sims[0].lifetime_minutes == 1200

            # Verify private Steam game details -> NO fake 0 hours!
            priv_sims = (
                await db.execute(
                    select(DriverSimulatorProfile).where(
                        DriverSimulatorProfile.driver_id == drv_private.id
                    )
                )
            ).scalars().all()
            assert len(priv_sims) == 0

            # Verify Steam outage preserved previously verified lifetime_minutes=888
            err_sim = (
                await db.execute(
                    select(DriverSimulatorProfile).where(
                        DriverSimulatorProfile.driver_id == drv_err.id,
                        DriverSimulatorProfile.simulator == "acc",
                    )
                )
            ).scalar_one()
            assert err_sim.lifetime_minutes == 888
            assert err_sim.sync_status == "error"

        await mock_client.aclose()

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Self-declared iRacing driver adds iRacing manually (must NOT enter verified iRacing directory!)
            r_self_ir = await client.put(
                "/api/v1/driver/simulators",
                headers={"Authorization": f"Bearer {tok_ir_self}"},
                json={"simulator": "iracing", "in_game_name": "SelfDeclaredIR", "primary_class": "GT3"},
            )
            assert r_self_ir.status_code == 200

            # AC-only driver enables No Hesi community tag strictly under Assetto Corsa (AC)
            r_nh = await client.put(
                "/api/v1/driver/simulators/no-hesi",
                headers={"Authorization": f"Bearer {tok_ac}"},
                json={"enabled": True},
            )
            assert r_nh.status_code == 200
            assert r_nh.json()["simulator"] == "ac"
            assert r_nh.json()["no_hesi_enabled"] is True

            hdr_member = {"Authorization": f"Bearer {tok_ac}"}

            # Verify accurate deduplicated directory counts (STATE C Verified Member)
            r_dirs = await client.get("/api/v1/public/drivers/directories", headers=hdr_member)
            assert r_dirs.status_code == 200
            dir_map = {d["key"]: d["eligible_driver_count"] for d in r_dirs.json()["directories"]}
            assert dir_map["acc"] == 5  # acc_spec, multi, trio, outage(preserved), hidden_stats
            assert dir_map["lmu"] == 2  # multi, trio
            assert dir_map["ac"] == 2   # ac_nohesi, trio
            assert dir_map["no_hesi"] == 1  # ac_nohesi ONLY
            assert dir_map["iracing"] == 1  # verified_iracer ONLY (self_declared excluded!)

            # Verify verified iRacing directory excludes self-declared iRacing driver
            r_ir_list = await client.get(
                "/api/v1/public/drivers?simulator=iracing&verified_only=true", headers=hdr_member
            )
            assert r_ir_list.status_code == 200
            ir_slugs = [d["slug"] for d in r_ir_list.json()]
            assert "verified-iracer-07" in ir_slugs
            assert "self-iracer-08" not in ir_slugs

            # Verify No Hesi directory contains AC driver ONLY and never adds hours to ACC/LMU
            r_nh_list = await client.get(
                "/api/v1/public/drivers?simulator=no_hesi&verified_only=true", headers=hdr_member
            )
            assert r_nh_list.status_code == 200
            nh_drivers = r_nh_list.json()
            assert [d["slug"] for d in nh_drivers] == ["ac-nohesi-02"]
            assert [s["simulator"] for s in nh_drivers[0]["simulators"]] == ["ac"]

            # Verify public profile independent hours vs privacy hiding
            r_trio = await client.get("/api/v1/public/drivers/trio-sim-04", headers=hdr_member)
            assert r_trio.status_code == 200
            trio_sims = {s["simulator"]: s for s in r_trio.json()["driver"]["simulators"]}
            assert trio_sims["acc"]["lifetime_minutes"] == 1500
            assert trio_sims["lmu"]["lifetime_minutes"] == 450
            assert trio_sims["ac"]["lifetime_minutes"] == 2100
            assert "asrt_member_since" in r_trio.json()["driver"]
            assert r_trio.json()["driver"]["asrt_participation"]["registered_events_count"] == 0

            # Hidden stats driver must hide lifetime_minutes publicly
            r_hid = await client.get("/api/v1/public/drivers/hidden-stats-09", headers=hdr_member)
            assert r_hid.status_code == 200
            hid_sim = r_hid.json()["driver"]["simulators"][0]
            assert hid_sim["hours_hidden_by_privacy"] is True
            assert hid_sim["lifetime_minutes"] is None

            # Manual sync cooldown test: drv_acc just synced, so manual refresh returns 429
            r_cool = await client.post(
                "/api/v1/driver/simulators/sync",
                headers={"Authorization": f"Bearer {tok_acc}"},
            )
            assert r_cool.status_code == 429

            # Steam unlink clears stored Steam playtime cleanly
            r_unlink = await client.post(
                "/api/v1/driver/providers/steam/unlink",
                headers={"Authorization": f"Bearer {tok_acc}"},
                json={"clear_stored_playtime": True},
            )
            assert r_unlink.status_code == 200
            assert r_unlink.json()["cleared_playtime"] is True
    finally:
        monkeypatch.delenv("STEAM_WEB_API_KEY", raising=False)
        get_settings.cache_clear()
        # Clean up test-created drivers/users so other session-scoped test modules stay isolated
        async with AsyncSessionLocal() as db:
            await db.execute(
                delete(DriverProfile).where(
                    DriverProfile.slug.in_(
                        [
                            "acc-spec-01",
                            "ac-nohesi-02",
                            "multi-sim-03",
                            "trio-sim-04",
                            "private-steam-05",
                            "outage-steam-06",
                            "verified-iracer-07",
                            "self-iracer-08",
                            "hidden-stats-09",
                        ]
                    )
                )
            )
            await db.commit()
