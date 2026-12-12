from asyncio import gather
from datetime import datetime, timedelta, timezone

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.core.security import create_access_token
from app.main import app
from app.models.drivers import DriverNotification, DriverProfile
from app.models.users import User


async def test_owner_can_confirm_race_entries_and_notify_the_right_drivers():
    async with AsyncSessionLocal() as db:
        owner = User(display_name="Race Operations Owner", role="owner")
        drivers = {name: User(display_name=name, role="driver") for name in ("Starter", "Reserve", "Late", "Unrelated")}
        db.add_all([owner, *drivers.values()])
        await db.flush()
        profiles = {
            name: DriverProfile(user_id=user.id, slug=f"race-operations-{name.lower()}", racing_name=name)
            for name, user in drivers.items()
        }
        db.add_all(profiles.values())
        await db.commit()

    owner_headers = {"Authorization": f"Bearer {create_access_token(subject=owner.id, role=owner.role)}"}
    driver_headers = {
        name: {"Authorization": f"Bearer {create_access_token(subject=user.id, role=user.role)}"}
        for name, user in drivers.items()
    }
    events_url = "/api/v1/admin/racing/events"
    starts_at = datetime.now(timezone.utc) + timedelta(days=1)
    race_title = "Race Operations Test".ljust(200, ".")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        race = await client.post(
            events_url,
            headers=owner_headers,
            json={
                "title": race_title,
                "simulator": "acc",
                "status": "registration_open",
                "max_entries": 1,
                "starts_at": starts_at.isoformat(),
            },
        )
        assert race.status_code == 201, race.text
        race_id = race.json()["id"]
        race_url = f"{events_url}/{race_id}"
        registration_url = f"/api/v1/driver/events/{race_id}/register"
        reminders_url = f"{race_url}/reminders"

        starter = await client.post(registration_url, headers=driver_headers["Starter"], json={})
        reserve = await client.post(registration_url, headers=driver_headers["Reserve"], json={})
        assert starter.json()["status"] == "registered"
        assert reserve.json()["status"] == "waitlist"
        starter_confirm = f"{race_url}/entries/{starter.json()['entry_id']}/confirm"
        reserve_confirm = f"{race_url}/entries/{reserve.json()['entry_id']}/confirm"

        assert (await client.post(starter_confirm, headers=driver_headers["Starter"])).status_code == 403
        assert (await client.post(reminders_url)).status_code == 401
        assert (await client.post(reserve_confirm, headers=owner_headers)).status_code == 409
        for _ in range(2):
            confirmed = await client.post(starter_confirm, headers=owner_headers)
            assert confirmed.status_code == 200, confirmed.text
            assert confirmed.json()["status"] == "confirmed"

        reminders = await gather(
            client.post(reminders_url, headers=owner_headers),
            client.post(reminders_url, headers=owner_headers),
        )
        assert all(response.status_code == 200 for response in reminders)
        assert sorted(response.json()["notified_count"] for response in reminders) == [0, 1]
        assert (await client.delete(registration_url, headers=driver_headers["Starter"])).status_code == 200

        restrictive = await client.patch(race_url, headers=owner_headers, json={"eligibility": "verified_member"})
        assert restrictive.status_code == 200, restrictive.text
        denied = await client.post(reserve_confirm, headers=owner_headers)
        assert denied.status_code == 409
        assert "membership" in denied.json()["detail"]
        assert (await client.patch(race_url, headers=owner_headers, json={"eligibility": "driver"})).status_code == 200

        promoted = await client.post(reserve_confirm, headers=owner_headers)
        assert promoted.status_code == 200, promoted.text
        assert promoted.json()["status"] == "confirmed"
        late = await client.post(registration_url, headers=driver_headers["Late"], json={})
        assert late.json()["status"] == "waitlist"
        assert (await client.post(reminders_url, headers=owner_headers)).json() == {"notified_count": 1}

        reschedule = {"starts_at": (starts_at + timedelta(hours=1)).isoformat()}
        for _ in range(2):
            assert (await client.patch(race_url, headers=owner_headers, json=reschedule)).status_code == 200
        for _ in range(2):
            cancelled = await client.patch(race_url, headers=owner_headers, json={"status": "cancelled"})
            assert cancelled.status_code == 200, cancelled.text
        assert (await client.post(reminders_url, headers=owner_headers)).status_code == 409

    event_link = f"/drivers/portal?tab=events&event={race_id}"
    async with AsyncSessionLocal() as db:
        notices = (await db.scalars(
            select(DriverNotification)
            .where(DriverNotification.link_href == event_link)
            .order_by(DriverNotification.created_at)
        )).all()
    title_by_driver = {
        name: [notice.title for notice in notices if notice.driver_id == profile.id]
        for name, profile in profiles.items()
    }
    registration_title = f"Event Registration: {race_title}"[:180]
    assert title_by_driver == {
        "Starter": [registration_title, "Race entry confirmed", "Race reminder"],
        "Reserve": [registration_title, "Race entry confirmed", "Race reminder", "Race details updated", "Race cancelled"],
        "Late": [registration_title, "Race details updated", "Race cancelled"],
        "Unrelated": [],
    }
