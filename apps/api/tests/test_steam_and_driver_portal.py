from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

from httpx import ASGITransport, AsyncClient, MockTransport, Request, Response
import pytest
from sqlalchemy import delete, select

from app.api.v1 import auth as auth_module
from app.core.database import AsyncSessionLocal
from app.core.middleware import rate_limiter
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.drivers import (
    DriverNotification,
    DriverProfile,
    DriverSimulatorProfile,
    TeamMembershipRequest,
)
from app.models.racing import EventEntry, RaceResult, RacingEvent
from app.models.users import AdminAuditLog, User
from app.services.steam import (
    SteamAuthError,
    SteamPublicProfile,
    fetch_steam_public_profile,
    verify_steam_openid_callback,
)


@pytest.mark.asyncio
async def test_steam_openid_cryptographic_verification_unit():
    # 1. Valid Steam check_authentication response -> extracts 17-digit SteamID64
    async def mock_valid_transport(request: Request) -> Response:
        assert request.method == "POST"
        assert b"openid.mode=check_authentication" in request.content
        return Response(200, text="ns:http://specs.openid.net/auth/2.0\nis_valid:true\n")

    async with AsyncClient(transport=MockTransport(mock_valid_transport)) as client:
        steam_id = await verify_steam_openid_callback(
            {
                "openid.mode": "id_res",
                "openid.claimed_id": "https://steamcommunity.com/openid/id/76561198012345678",
                "openid.sig": "mock-sig",
            },
            http_client=client,
        )
    assert steam_id == "76561198012345678"

    # 2. Forged signature -> Steam returns is_valid:false -> rejected
    async def mock_invalid_transport(_request: Request) -> Response:
        return Response(200, text="ns:http://specs.openid.net/auth/2.0\nis_valid:false\n")

    async with AsyncClient(transport=MockTransport(mock_invalid_transport)) as client:
        with pytest.raises(SteamAuthError) as exc_info:
            await verify_steam_openid_callback(
                {
                    "openid.mode": "id_res",
                    "openid.claimed_id": "https://steamcommunity.com/openid/id/76561198012345678",
                },
                http_client=client,
            )
    assert exc_info.value.code == "invalid_signature"

    # 3. Cancelled by user -> clean cancelled error
    with pytest.raises(SteamAuthError) as cancel_exc:
        await verify_steam_openid_callback({"openid.mode": "cancel"})
    assert cancel_exc.value.code == "cancelled"


@pytest.mark.asyncio
async def test_steam_profile_import_keeps_api_key_out_of_request_url():
    steam_id = "76561198012345678"
    test_key = "test-steam-web-api-key"

    def handle_profile_request(request: Request) -> Response:
        assert request.headers["x-webapi-key"] == test_key
        assert dict(request.url.params) == {"steamids": steam_id}
        return Response(200, json={"response": {"players": [{"personaname": "Grid Tester"}]}})

    async with AsyncClient(transport=MockTransport(handle_profile_request)) as client:
        profile = await fetch_steam_public_profile(steam_id, steam_web_api_key=test_key, http_client=client)

    assert profile.import_source == "steam_web_api"
    assert profile.display_name == "Grid Tester"


@pytest.mark.asyncio
async def test_steam_login_callback_duplicate_prevention_onboarding_portal_and_admin_review(
    monkeypatch,
):
    rate_limiter.clear()
    test_steam_id = "76561198099887766"

    async def fake_verify(query_params, **_kwargs):
        if query_params.get("openid.mode") == "cancel":
            raise SteamAuthError("cancelled", "User cancelled")
        return test_steam_id

    async def fake_import(steam_id_64, **_kwargs):
        return SteamPublicProfile(
            steam_id_64=steam_id_64,
            profile_url=f"https://steamcommunity.com/profiles/{steam_id_64}",
            display_name="Apex India",
            avatar_url="https://avatars.steamstatic.com/example.jpg",
            country_code="IN",
            import_source="steam_web_api",
            notes="Mocked official Steam Web API response for unit test",
        )

    monkeypatch.setattr(auth_module, "verify_steam_openid_callback", fake_verify)
    monkeypatch.setattr(auth_module, "fetch_steam_public_profile", fake_import)

    # Use a scheduled one-seat race to exercise a confirmed entry and a waitlisted entry.
    async with AsyncSessionLocal() as db:
        owner = (
            await db.execute(select(User).where(User.email == "portal-owner@asrt.local"))
        ).scalar_one_or_none()
        if owner is None:
            owner = User(
                email="portal-owner@asrt.local",
                password_hash=hash_password("PortalOwnerPass!2026"),
                display_name="Portal Owner",
                role="owner",
                is_active=True,
            )
            db.add(owner)
        now = datetime.now(timezone.utc)
        evt = RacingEvent(
            slug="portal-e2e-monza",
            title="ASRT Monza Open Test",
            simulator="acc",
            track_name="Monza",
            car_class="GT3",
            status="scheduled",
            max_entries=1,
            registration_opens_at=now - timedelta(days=1),
            registration_closes_at=now + timedelta(days=4),
            starts_at=now + timedelta(days=5),
            ends_at=now + timedelta(days=5, hours=2),
        )
        db.add(evt)
        waitlist_user = User(display_name="Portal waitlist driver", role="driver", is_active=True)
        db.add(waitlist_user)
        await db.flush()
        db.add(DriverProfile(user_id=waitlist_user.id, slug="portal-waitlist-driver", racing_name=waitlist_user.display_name))
        await db.commit()
        owner_id, evt_id, waitlist_user_id = owner.id, evt.id, waitlist_user.id

    owner_jwt = create_access_token(subject=owner_id, role="owner")
    waitlist_headers = {"Authorization": f"Bearer {create_access_token(subject=waitlist_user_id, role='driver')}"}
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(
            transport=transport, base_url="http://test", follow_redirects=False
        ) as client:
            async def start_race_login():
                start = await client.get("/api/v1/auth/steam/login", params={"event": evt_id})
                assert start.status_code == 302
                return_to = parse_qs(urlparse(start.headers["location"]).query)["openid.return_to"][0]
                query = parse_qs(urlparse(return_to).query)
                assert query["event"] == [evt_id]
                return {
                    "state": query["state"][0],
                    "event": evt_id,
                    "openid.mode": "id_res",
                    "openid.return_to": return_to,
                    "openid.claimed_id": f"https://steamcommunity.com/openid/id/{test_steam_id}",
                    "openid.signed": "claimed_id,return_to",
                }

            guest_race = await client.get("/api/v1/public/racing/events/portal-e2e-monza")
            assert guest_race.status_code == 200
            assert guest_race.json()["id"] == evt_id
            assert guest_race.json()["status"] == "registration_open"

            # 1. Start Steam OpenID login -> 302 to Steam + sets signed state cookie
            start = await client.get("/api/v1/auth/steam/login")
            assert start.status_code == 302
            loc = start.headers["location"]
            assert loc.startswith("https://steamcommunity.com/openid/login?")
            return_to = parse_qs(urlparse(loc).query)["openid.return_to"][0]
            state_nonce = parse_qs(urlparse(return_to).query)["state"][0]

            # 2. Forged state rejected cleanly
            bad_state = await client.get(
                "/api/v1/auth/steam/callback?state=forged_nonce&openid.mode=id_res"
            )
            assert bad_state.status_code == 302
            assert "reason=invalid_state" in bad_state.headers["location"]

            # 3. Cancelled login handled gracefully
            cancel_params = await start_race_login()
            cancel_params["openid.mode"] = "cancel"
            cancelled = await client.get(
                "/api/v1/auth/steam/callback", params=cancel_params
            )
            assert cancelled.status_code == 302
            cancel_target = urlparse(cancelled.headers["location"])
            assert cancel_target.path == "/drivers/portal"
            assert parse_qs(cancel_target.query)["auth_status"] == ["cancelled"]
            assert parse_qs(cancel_target.query)["event"] == [evt_id]

            unsigned_callback = await start_race_login()
            unsigned_callback["openid.signed"] = "claimed_id"
            rejected = await client.get("/api/v1/auth/steam/callback", params=unsigned_callback)
            assert parse_qs(urlparse(rejected.headers["location"]).query)["reason"] == ["invalid_return_to"]
            assert "asrt_session" not in client.cookies

            # 4. Successful first-time Steam login -> creates User + DriverProfile + HttpOnly session cookie
            cb = await client.get(
                "/api/v1/auth/steam/callback", params=await start_race_login()
            )
            assert cb.status_code == 302
            onboarding_target = urlparse(cb.headers["location"])
            assert onboarding_target.path == "/drivers/onboarding"
            assert parse_qs(onboarding_target.query) == {"welcome": ["1"], "event": [evt_id]}
            assert "asrt_session" in client.cookies

            # 5. /auth/me reflects active verified Steam session
            me = await client.get("/api/v1/auth/me")
            assert me.status_code == 200
            me_json = me.json()
            assert me_json["authenticated"] is True
            assert me_json["driver"]["steam_verified"] is True
            assert me_json["driver"]["steam_import_source"] == "steam_web_api"
            driver_id = me_json["driver"]["id"]

            # 6. Partial onboarding save (resume later) -> persists progress
            step1 = await client.patch(
                "/api/v1/driver/onboarding",
                json={
                    "step": 2,
                    "complete": False,
                    "racing_name": "Apex India",
                    "car_number": "47",
                    "country_code": "IN",
                    "experience_level": "experienced",
                    "preferred_classes": ["GT3", "LMGT3"],
                    "simulators": [
                        {"simulator": "acc", "in_game_name": "ApexIN", "primary_class": "GT3"},
                        {"simulator": "lmu", "in_game_name": "ApexIN", "primary_class": "LMGT3"},
                    ],
                },
            )
            assert step1.status_code == 200
            assert step1.json()["onboarding_status"] == "in_progress"
            assert step1.json()["onboarding_step"] == 2

            # 7. Finalize onboarding with explicit consent
            finish = await client.patch(
                "/api/v1/driver/onboarding",
                json={
                    "step": 5,
                    "complete": True,
                    "bio": "Endurance GT driver competing across India & EU splits.",
                    "achievements": [
                        {"title": "24H Endurance Finisher", "simulator": "ACC", "year": 2025}
                    ],
                    "profile_display_consent": True,
                    "stats_display_consent": True,
                    "is_public": True,
                    "show_country_publicly": True,
                },
            )
            assert finish.status_code == 200
            assert finish.json()["onboarding_status"] == "completed"
            assert finish.json()["profile"]["achievements_json"][0]["verification_status"] == "self_declared"

            # 8. Second Steam login recognizes existing account (no duplicate!) and routes to /drivers/portal
            cb2 = await client.get(
                "/api/v1/auth/steam/callback", params=await start_race_login()
            )
            assert cb2.status_code == 302
            portal_target = urlparse(cb2.headers["location"])
            assert portal_target.path == "/drivers/portal"
            assert parse_qs(portal_target.query) == {"tab": ["events"], "event": [evt_id]}

            async with AsyncSessionLocal() as db:
                same_steam = (
                    await db.execute(
                        select(DriverProfile).where(DriverProfile.steam_id_64 == test_steam_id)
                    )
                ).scalars().all()
                assert len(same_steam) == 1

            # 9. Driver Portal actions: Avatar PNG upload, simulator add/delete, team request, event register/withdraw, privacy, export
            valid_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
            up = await client.post(
                "/api/v1/driver/avatar",
                files={"file": ("face.png", valid_png, "image/png")},
            )
            assert up.status_code == 201
            assert up.json()["original_preserved"] is True

            sim_add = await client.put(
                "/api/v1/driver/simulators",
                json={"simulator": "iracing", "in_game_name": "ApexIR", "primary_class": "GT3"},
            )
            assert sim_add.status_code == 200
            assert sim_add.json()["verification_status"] == "self_declared"

            sim_del = await client.delete("/api/v1/driver/simulators/iracing")
            assert sim_del.status_code == 200

            team_req = await client.post(
                "/api/v1/driver/team-requests",
                json={
                    "team_name": "Sim Shepherds",
                    "requested_simulators": ["acc", "lmu"],
                    "preferred_role": "Endurance Driver",
                    "motivation": "Committed to clean multi-class endurance preparation with ASRT.",
                },
            )
            assert team_req.status_code == 201
            req_id = team_req.json()["id"]

            # Owner approves driver profile & Sim Shepherds request (with audit log!)
            rev = await client.patch(
                f"/api/v1/admin/drivers/{driver_id}/review",
                headers={"Authorization": f"Bearer {owner_jwt}"},
                json={"approval_status": "approved", "approval_notes": "Welcome to the grid."},
            )
            assert rev.status_code == 200
            assert rev.json()["approval_status"] == "approved"

            team_dec = await client.patch(
                f"/api/v1/admin/team-requests/{req_id}",
                headers={"Authorization": f"Bearer {owner_jwt}"},
                json={"status": "approved", "review_notes": "Accepted to Sim Shepherds ACC/LMU."},
            )
            assert team_dec.status_code == 200

            # Event registration & withdrawal
            reg = await client.post(
                f"/api/v1/driver/events/{evt_id}/register",
                json={"car_number": "47", "car_model": "Ferrari 296 GT3"},
            )
            assert reg.status_code == 201
            assert reg.json()["status"] == "registered"

            waitlisted = await client.post(f"/api/v1/driver/events/{evt_id}/register", headers=waitlist_headers, json={})
            assert waitlisted.status_code == 201
            assert waitlisted.json()["status"] == "waitlist"
            waitlist_dashboard = await client.get("/api/v1/driver/dashboard", headers=waitlist_headers, params={"event": evt_id})
            assert waitlist_dashboard.status_code == 200
            assert waitlist_dashboard.json()["registrations"][0]["entry_status"] == "waitlist"

            dup_reg = await client.post(
                f"/api/v1/driver/events/{evt_id}/register",
                json={"car_number": "47"},
            )
            assert dup_reg.status_code == 409

            # Dashboard shows all real persisted state
            dash = await client.get("/api/v1/driver/dashboard", params={"event": evt_id})
            assert dash.status_code == 200
            dj = dash.json()
            assert dj["profile"]["is_sim_shepherd"] is True
            assert len(dj["registrations"]) == 1
            assert dj["selected_event"]["id"] == evt_id
            assert dj["registrations"][0]["entry_status"] == "registered"
            assert dj["unread_notifications_count"] >= 3

            # Mark all notifications read
            read_all = await client.post("/api/v1/driver/notifications/read-all")
            assert read_all.status_code == 200

            # Withdraw event registration
            wd = await client.delete(f"/api/v1/driver/events/{evt_id}/register")
            assert wd.status_code == 200

            # Privacy consent revocation hides public visibility automatically
            priv = await client.patch(
                "/api/v1/driver/privacy",
                json={"profile_display_consent": False},
            )
            assert priv.status_code == 200
            assert priv.json()["is_public"] is False

            # Portable JSON data export
            exp = await client.get("/api/v1/driver/export")
            assert exp.status_code == 200
            assert exp.json()["driver_profile"]["steam_id_64"] == test_steam_id

            # Confirmed account deletion workflow
            bad_del = await client.post(
                "/api/v1/driver/account/delete",
                json={"confirm_phrase": "wrong"},
            )
            assert bad_del.status_code == 400

            ok_del = await client.post(
                "/api/v1/driver/account/delete",
                json={"confirm_phrase": "DELETE MY ACCOUNT"},
            )
            assert ok_del.status_code == 200

            # Session is now logged out / deactivated
            me_after = await client.get("/api/v1/auth/me")
            assert me_after.json()["authenticated"] is False

            # Admin audit logs recorded both actions
            logs = await client.get(
                "/api/v1/admin/audit-logs",
                headers={"Authorization": f"Bearer {owner_jwt}"},
            )
            assert logs.status_code == 200
            log_actions = {row["action"] for row in logs.json()}
            assert "admin.driver.review" in log_actions
            assert "admin.team_request.approved" in log_actions
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(EventEntry).where(EventEntry.event_id == evt_id))
            await db.execute(delete(RacingEvent).where(RacingEvent.id == evt_id))
            await db.execute(delete(TeamMembershipRequest))
            await db.execute(delete(DriverNotification))
            await db.execute(delete(DriverSimulatorProfile))
            await db.execute(delete(DriverProfile))
            await db.execute(delete(User).where(User.id == waitlist_user_id))
            await db.commit()


@pytest.mark.asyncio
async def test_public_race_detail_respects_driver_visibility_and_result_verification():
    async with AsyncSessionLocal() as db:
        owner = User(display_name="Race result verifier", role="owner")
        public_driver = DriverProfile(slug="public-race-driver", racing_name="Public Racer", is_public=True)
        private_driver = DriverProfile(slug="private-race-driver", racing_name="Private racer identity")
        race = RacingEvent(slug="privacy-test-race", title="Privacy test race", simulator="acc", status="completed")
        db.add_all([owner, public_driver, private_driver, race])
        await db.flush()
        race_id, owner_id = race.id, owner.id
        driver_ids = [public_driver.id, private_driver.id]
        db.add_all([
            EventEntry(event_id=race_id, driver_id=public_driver.id, car_number="5", status="confirmed"),
            EventEntry(
                event_id=race_id,
                driver_id=private_driver.id,
                car_number="12",
                car_model="Private driver vehicle",
                team_name="Private driver team",
                status="confirmed",
            ),
            RaceResult(
                event_id=race_id,
                driver_id=private_driver.id,
                position=1,
                laps_completed=42,
                verified_by_user_id=owner_id,
            ),
            RaceResult(event_id=race_id, driver_id=public_driver.id, position=2, laps_completed=40),
        ])
        await db.commit()

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/v1/public/racing/events/privacy-test-race")
        assert response.status_code == 200
        data = response.json()
        entries = {entry["driver_name"]: entry for entry in data["entries"]}
        assert entries["Public Racer"]["driver_slug"] == "public-race-driver"
        assert entries["Public Racer"]["car_number"] == "5"
        assert entries["Private driver"] == {
            "driver_name": "Private driver",
            "driver_slug": None,
            "car_number": None,
            "car_model": None,
            "team_name": None,
            "status": "confirmed",
        }
        assert len(data["results"]) == 1
        result = data["results"][0]
        assert result["driver_name"] == "Private driver"
        assert result["position"] == 1
        assert result["laps_completed"] == 42
        assert result["verified"] is True
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(EventEntry).where(EventEntry.event_id == race_id))
            await db.execute(delete(RaceResult).where(RaceResult.event_id == race_id))
            await db.execute(delete(RacingEvent).where(RacingEvent.id == race_id))
            await db.execute(delete(DriverProfile).where(DriverProfile.id.in_(driver_ids)))
            await db.execute(delete(User).where(User.id == owner_id))
            await db.commit()
