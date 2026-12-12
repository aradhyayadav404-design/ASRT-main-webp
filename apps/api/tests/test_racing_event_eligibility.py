from contextlib import closing
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from httpx import ASGITransport, AsyncClient
import pytest

from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.core.security import create_access_token
from app.main import app
from app.models.drivers import DriverProfile
from app.models.users import User


async def test_owner_can_set_race_eligibility_and_server_enforces_it():
    async with AsyncSessionLocal() as db:
        roles = {
            "owner": "owner",
            "steam": "driver",
            "expired": "driver",
            "member": "driver",
            "shepherd": "driver",
        }
        users = {
            key: User(display_name=f"Eligibility {key}", role=role, is_active=True)
            for key, role in roles.items()
        }
        db.add_all(users.values())
        await db.flush()
        now = datetime.now(timezone.utc)
        profiles = {}
        for index, (key, user) in enumerate(users.items()):
            has_guild_verification = key in {"expired", "member", "shepherd"}
            profiles[key] = DriverProfile(
                user_id=user.id,
                slug=f"race-eligibility-{key}",
                racing_name=f"Eligibility {key}",
                steam_id_64=str(76561198100001000 + index),
                steam_verified_at=now,
                discord_user_id=str(90000000000100000 + index),
                discord_server_member_verified=has_guild_verification,
                discord_server_verified_at=(
                    now - timedelta(hours=get_settings().discord_membership_verification_ttl_hours + 1)
                    if key == "expired" else now if has_guild_verification else None
                ),
                is_sim_shepherd=key == "shepherd",
            )
        db.add_all(profiles.values())
        await db.commit()

    headers = {
        key: {"Authorization": f"Bearer {create_access_token(subject=user.id, role=user.role)}"}
        for key, user in users.items()
    }
    admin_url = "/api/v1/admin/racing/events"
    public_url = "/api/v1/public/racing/events"
    payload = {"simulator": "acc", "status": "registration_open"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        event_ids = {}
        for rule, override in (("driver", {}), ("verified_member", {"eligibility": "verified_member"})):
            response = await client.post(
                admin_url, headers=headers["owner"], json={**payload, "title": f"Eligibility {rule} race", **override},
            )
            assert response.status_code == 201, response.text
            assert response.json()["eligibility"] == rule
            event_ids[rule] = response.json()["id"]
            if rule == "verified_member":
                member_event_slug = response.json()["slug"]

        member_event_id = event_ids["verified_member"]
        event_update_url = f"{admin_url}/{member_event_id}"
        member_registration_url = f"/api/v1/driver/events/{member_event_id}/register"
        detail_url = f"{public_url}/{member_event_slug}"
        assert (await client.get(detail_url)).json()["eligibility"] == "verified_member"
        public_events = (await client.get(public_url)).json()
        assert next(event for event in public_events if event["id"] == member_event_id)["eligibility"] == "verified_member"

        assert (await client.post(member_registration_url, json={})).status_code == 401
        for key in ("steam", "expired", "owner"):
            denied = await client.post(member_registration_url, headers=headers[key], json={})
            assert denied.status_code == 403, denied.text
            dashboard = await client.get(
                f"/api/v1/driver/dashboard?event={member_event_id}", headers=headers[key],
            )
            assert dashboard.status_code == 200, dashboard.text
            assert dashboard.json()["selected_event"]["registration_block_reason"] == denied.json()["detail"]
        open_registration_url = f"/api/v1/driver/events/{event_ids['driver']}/register"
        assert (await client.post(open_registration_url, headers=headers["steam"], json={})).status_code == 201
        assert (await client.post(member_registration_url, headers=headers["member"], json={})).status_code == 201

        invalid_post = await client.post(
            admin_url, headers=headers["owner"], json={**payload, "title": "Invalid Eligibility", "eligibility": "anybody"},
        )
        assert invalid_post.status_code == 422
        invalid_patch = await client.patch(
            event_update_url, headers=headers["owner"], json={"eligibility": None, "status": "cancelled"},
        )
        assert invalid_patch.status_code == 422
        detail = (await client.get(detail_url)).json()
        assert detail["eligibility"] == "verified_member"
        assert detail["status"] == "registration_open"

        updated = await client.patch(
            event_update_url, headers=headers["owner"], json={"eligibility": "sim_shepherd"},
        )
        assert updated.status_code == 200, updated.text
        admin_events = (await client.get(admin_url, headers=headers["owner"])).json()
        assert next(event for event in admin_events if event["id"] == member_event_id)["eligibility"] == "sim_shepherd"

        # Changing a rule does not cancel an existing entry or prevent withdrawal.
        assert (await client.delete(member_registration_url, headers=headers["member"])).status_code == 200
        denied_again = await client.post(member_registration_url, headers=headers["member"], json={})
        assert denied_again.status_code == 403
        assert "Sim Shepherds" in denied_again.json()["detail"]
        shepherd_registration = await client.post(member_registration_url, headers=headers["shepherd"], json={})
        assert shepherd_registration.status_code == 201, shepherd_registration.text

        async with AsyncSessionLocal() as db:
            shepherd = await db.get(DriverProfile, profiles["shepherd"].id)
            shepherd.discord_server_member_verified = False
            await db.commit()
        assert (await client.delete(member_registration_url, headers=headers["shepherd"])).status_code == 200
        assert (await client.post(member_registration_url, headers=headers["shepherd"], json={})).status_code == 403


def test_eligibility_migration_preserves_existing_races(tmp_path: Path):
    api_dir = Path(__file__).resolve().parents[1]
    database = tmp_path / "races.db"
    env = {**os.environ, "DATABASE_URL_SYNC": f"sqlite:///{database.as_posix()}"}

    def upgrade(revision: str) -> None:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", revision],
            cwd=api_dir, env=env, check=True, capture_output=True, text=True,
        )

    upgrade("d4a8e2f7c901")
    with closing(sqlite3.connect(database)) as db:
        db.execute(
            """
            INSERT INTO racing_events (id, slug, title, simulator, track_name, car_class, status,
                                       briefing_markdown, schedule_json, created_at, updated_at)
            VALUES ('legacy-id', 'legacy-race', 'Legacy Race', 'acc', '', '', 'registration_open',
                    '', '[]', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            """
        )
        db.commit()

    upgrade("head")
    with closing(sqlite3.connect(database)) as db:
        assert db.execute("SELECT slug, status, eligibility FROM racing_events").fetchone() == (
            "legacy-race", "registration_open", "driver",
        )
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE racing_events SET eligibility = 'invalid'")
