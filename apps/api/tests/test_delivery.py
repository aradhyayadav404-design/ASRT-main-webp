import asyncio
from datetime import timedelta
import re

from httpx import AsyncClient, ASGITransport
import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.database import get_db, build_async_engine
from app.models import Base
from sqlalchemy.ext.asyncio import async_sessionmaker
from app.core.security import create_access_token
from app.main import app
from app.models.base import generate_uuid, utc_now
from app.models.content import NewsletterSubscriber
from app.models.drivers import DriverNotification, DriverProfile, DriverSimulatorProfile
from app.models.email_system import EmailCampaign, EmailSenderConfig
from app.models.notifications import NotificationDelivery as Delivery, NotificationJob as Job
from app.models.notifications import WorkerHeartbeat
from app.models.users import User
from app.services import email_service
from app.services.delivery import MAX_ATTEMPTS, run_email_pass
from app.services.notifications import run_reminder_pass


def auth(user):
    return {"Authorization": "Bearer " + create_access_token(subject=user.id, role=user.role)}


@pytest.fixture
async def sessions(tmp_path, monkeypatch):
    # Exercise the real ASGI routes with an isolated outbox per test.
    engine = build_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'worker.db').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    async def isolated_db():
        async with factory() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_db, isolated_db)
    monkeypatch.setattr("app.worker.AsyncSessionLocal", factory)
    yield factory
    await engine.dispose()


@pytest.fixture
async def participants(monkeypatch, sessions):
    monkeypatch.setattr(get_settings(), "discord_guild_id", "112233445566778899")
    async with sessions() as db:
        people = [User(display_name="Owner", role="owner"), User(display_name="Driver"), User(display_name="Reserve")]
        db.add_all(people)
        await db.flush()
        owner, user, reserve = people
        driver = DriverProfile(
            user_id=user.id, slug=generate_uuid(), racing_name="First driver",
            steam_id_64="76561112345678901",
            steam_verified_at=utc_now(), steam_import_source="steam_openid",
            discord_user_id="112233445566778800",
            discord_notify_enabled=True, discord_server_member_verified=True, discord_server_verified_at=utc_now(),
        )
        other = DriverProfile(user_id=reserve.id, slug=generate_uuid(), racing_name="Second driver")
        db.add_all([driver, other])
        await db.flush()
        db.add(DriverSimulatorProfile(
            driver_id=driver.id, simulator="ac", ownership_detected=True, verification_status="provider_verified",
            activity_tags_json=["no_hesi"], last_synced_at=utc_now(), sync_status="synced",
        ))
        sender = EmailSenderConfig(sender_key="community_events", display_name="ASRT", is_verified=True, is_active=True)
        db.add(sender)
        await db.commit()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1/") as client:
        yield client, owner, user, reserve, driver


async def arc_token(client, owner, scope="notifications:deliver"):
    res = await client.post("integrations/admin/service-tokens", headers=auth(owner), json={
        "name": "Race test", "service_type": "arc_bot", "scopes": [scope],
    })
    assert res.status_code == 201, res.text
    return {"Authorization": "Bearer " + res.json()["raw_token"]}


async def test_announcement_scope_eligibility_and_recovery(participants, sessions):
    client, owner, user, reserve, driver = participants
    claim = "integrations/arc/notifications/claim"
    api = "admin/notifications"
    payload = dict(idempotency_key=generate_uuid(), approved=True, title="AC server schedule", message="Practice tonight",
                   audience="no_hesi", channels=["portal", "discord", "email"])
    assert (await client.post(api, headers=auth(reserve), json=payload)).status_code == 403
    assert (await client.post(api, headers=auth(owner), json={**payload, "approved": False})).status_code == 422
    result = await client.post(api, headers=auth(owner), json=payload)
    assert result.status_code == 200, result.text
    assert result.json()["recipients"] >= 1
    job_id = result.json()["id"]
    assert (await client.post(api, headers=auth(owner), json=payload)).json() == {"id": job_id, "duplicate": True}
    assert (await client.post(api, headers=auth(owner), json={**payload, "title": "New"})).status_code == 409
    history = (await client.get(api, headers=auth(owner))).json()
    entries = next(row["deliveries"] for row in history["jobs"] if row["id"] == job_id)
    assert {"delivered", "queued", "suppressed"} <= {item["status"] for item in entries}
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(DriverNotification).where(
            DriverNotification.title == payload["title"], DriverNotification.driver_id == driver.id,
        )) == 1
    assert (await client.post(claim)).status_code == 401
    assert (await client.post(claim, headers=await arc_token(client, owner, "events:read"))).status_code == 403
    token = await arc_token(client, owner)
    delivery = (await client.post(claim, headers=token)).json()["delivery"]
    assert delivery["destination"] == "dm" and delivery["destination_id"] == driver.discord_user_id
    assert (await client.post(claim, headers=token)).json()["delivery"] is None
    async with sessions() as db:
        item = await db.get(Delivery, delivery["id"])
        item.due_at = utc_now() - timedelta(seconds=1)  # lost reply / ARC restarted
        await db.commit()
    next_claim = (await client.post(claim, headers=token)).json()["delivery"]
    assert next_claim["id"] == delivery["id"] and next_claim["lease"] != delivery["lease"]
    ack = f'integrations/arc/notifications/{delivery["id"]}/ack'
    receipt = {"lease": delivery["lease"], "outcome": "delivered", "message_id": "123456789012345678"}
    assert (await client.post(ack, headers=token, json=receipt)).status_code == 409
    receipt["lease"] = next_claim["lease"]
    assert (await client.post(ack, headers=token, json=receipt)).json()["status"] == "delivered"
    assert (await client.post(ack, headers=token, json=receipt)).status_code == 409


async def test_real_driver_link_and_race_queue(participants, sessions, monkeypatch):
    client, owner, user, reserve, driver = participants
    address = f"{driver.slug}@example.org"
    relay = []
    async def fake_sender(sender, **payload):
        relay.append(payload)
        return ("verification" in payload["subject"].lower(), "")
    monkeypatch.setattr(email_service, "send_via_sender_config", fake_sender)
    prefs = "driver/delivery"
    assert (await client.post(prefs + "/challenge", headers=auth(user), json={"email": address})).status_code == 200
    code = re.search(r"\d{8}", relay.pop()["body_text"])[0]
    choices = dict(code=code, community=True, pit_shop=False)
    assert (await client.put(prefs, headers=auth(reserve), json=choices)).status_code == 400
    saved = (await client.put(prefs, headers=auth(user), json=choices)).json()
    assert saved["email"] == address and saved["community"] and not saved["pit_shop"]
    race = await client.post("admin/racing/events", headers=auth(owner), json={
        "title": "Durable reminder test", "simulator": "acc", "max_entries": 1, "status": "registration_open",
        "starts_at": (utc_now() + timedelta(minutes=45)).isoformat(),
    })
    race_id = race.json()["id"]
    register = f"driver/events/{race_id}/register"
    assert (await client.post(register, headers=auth(user), json={})).json()["status"] == "registered"
    assert (await client.post(register, headers=auth(reserve), json={})).json()["status"] == "waitlist"
    async with sessions() as db:
        await run_reminder_pass(db)
        await run_reminder_pass(db)
        assert await db.scalar(select(func.count()).select_from(Delivery).join(Job).where(
            Job.event_id == race_id, Job.audience == "reminder", Delivery.channel == "portal"
        )) == 1
        await run_email_pass(db)
        assert [item["to_email"] for item in relay] == [address, address]
        failed = (await db.scalars(select(Delivery).where(
            Delivery.driver_id == driver.id, Delivery.channel == "email"
        ))).all()
        assert len(failed) == 2 and all(f.status == "retrying" for f in failed)
        assert all(f.attempts == 1 for f in failed)
        for item in failed:
            item.due_at = utc_now() - timedelta(seconds=1)
            item.attempts = MAX_ATTEMPTS - 1
        await db.commit()
        await run_email_pass(db)
        assert len(relay) == 4
        assert all(f.status == "failed" for f in failed)
    assert (await client.post(f"admin/notifications/{failed[0].job_id}/retry", headers=auth(owner))).json()["queued"] == 1
    # Discord still progresses even when SMTP is unavailable.
    token = await arc_token(client, owner)
    claim = "integrations/arc/notifications/claim"
    item = (await client.post(claim, headers=token)).json()["delivery"]
    assert item["event_id"] == race_id
    result = await client.post(f'integrations/arc/notifications/{item["id"]}/ack', headers=token,
                               json={"lease": item["lease"], "outcome": "blocked"})
    assert result.json()["status"] == "suppressed"
    await client.delete(register, headers=auth(user))
    assert (await client.post(claim, headers=token)).json()["delivery"] is None
    async with sessions() as db:
        await run_email_pass(db)
        assert len(relay) == 4
        assert (await db.get(Delivery, failed[0].id)).status == "suppressed"
    await client.delete(prefs, headers=auth(user))


async def test_marketing_consent_filtered_before_and_after_queue(participants, sessions, monkeypatch):
    client, owner, *_ = participants
    sent = []
    async def fake_sender(sender, **payload):
        sent.append(payload["to_email"])
        return True, ""
    monkeypatch.setattr(email_service, "send_via_sender_config", fake_sender)
    async with sessions() as db:
        subs = [NewsletterSubscriber(
            email=f"{generate_uuid()}@example.org", consent_given=True, is_verified=True,
            subscribed_community_events=i != 0, subscribed_pit_shop=i == 0, unsubscribe_token=generate_uuid(),
        ) for i in range(3)]
        db.add_all(subs)
        await db.commit()
    api = "admin/email/campaigns"
    created = await client.post(api, headers=auth(owner), json={
        "subject": "Season calendar", "body_text": "Race dates are available", "sender_key": "community_events",
        "audience_filter": "all_verified",
    })
    campaign = created.json()["id"]
    await client.post(f"{api}/{campaign}/approve", headers=auth(owner))
    result = await client.post(f"{api}/{campaign}/send", headers=auth(owner))
    assert result.json()["status"] == "sending" and not sent
    assert (await client.post(f"{api}/{campaign}/send", headers=auth(owner))).status_code == 400
    await client.post(f"public/email/unsubscribe/{subs[1].unsubscribe_token}")
    async with sessions() as db:
        await run_email_pass(db)
        assert subs[0].email not in sent and subs[1].email not in sent and sent.count(subs[2].email) == 1
        row = await db.get(EmailCampaign, campaign)
        assert row.failed_count == 1 and row.status == "partial"


async def test_worker_recovery_and_heartbeat(participants, sessions):
    from app.worker import _run_once

    client, owner, user, *_ = participants
    route = "admin/notifications"
    async def task(db):
        raise OSError("Do not expose this provider error")

    assert (await client.get(route, headers=auth(user))).status_code == 403
    assert not (await client.get(route, headers=auth(owner))).json()["workers"]
    await _run_once(task, 60)
    failed = await client.get(route, headers=auth(owner))
    assert failed.json()["workers"][0]["status"] == "error"
    assert "provider error" not in failed.text
    async with sessions() as db:
        heartbeat = await db.get(WorkerHeartbeat, "task")
        heartbeat.completed_at = utc_now() - timedelta(seconds=181)
        await db.commit()
    assert (await client.get(route, headers=auth(owner))).json()["workers"][0]["status"] == "stale"

    async def recovered(db):
        return 2
    recovered.__name__ = task.__name__
    await _run_once(recovered, 60)
    rows = (await client.get(route, headers=auth(owner))).json()["workers"]
    assert len(rows) == 1 and rows[0]["status"] == "ok" and rows[0]["processed"] == 2


async def test_scheduled_campaign_cancellation_and_worker_restart(participants, sessions):
    from app.worker import _run_once

    client, owner, user, *_ = participants
    async with sessions() as db:
        db.add_all(NewsletterSubscriber(
            email=f"{i}@example.org", consent_given=True, is_verified=True,
            subscribed_community_events=True, unsubscribe_token=generate_uuid(),
        ) for i in range(201))
        await db.commit()
    recipients = (await client.get("admin/email/subscribers", headers=auth(owner))).json()
    assert recipients["counts"]["community_verified"] == 201 and len(recipients["subscribers"]) == 200

    route = "admin/email/campaigns"
    payload = dict(sender_key="community_events", subject="Next race", body_text="First race.",
                   scheduled_for=(utc_now() + timedelta(hours=2)).isoformat())
    assert (await client.post(route, headers=auth(owner), json={**payload, "scheduled_for":"2000-01-01T01:00"})).status_code == 422
    for cancel in (True, False):
        campaign = (await client.post(route, headers=auth(owner), json=payload)).json()["id"]
        path = f"{route}/{campaign}"
        assert (await client.get(path, headers=auth(user))).status_code == 403
        assert (await client.get(path, headers=auth(owner))).json()["body_text"] == "First race."
        approved = await client.post(path + "/approve", headers=auth(owner))
        assert approved.json()["status"] == "scheduled"
        assert (await client.post(path + "/send", headers=auth(owner))).status_code == 400
        if cancel:
            assert (await client.post(path + "/cancel", headers=auth(owner))).status_code == 200
            assert (await client.post(path + "/approve", headers=auth(owner))).status_code == 400
        async with sessions() as db:
            record = await db.get(EmailCampaign, campaign)
            record.scheduled_for = utc_now() - timedelta(seconds=1)
            await db.commit()
    for _ in range(2):
        await _run_once(email_service.run_due_email_campaigns_pass, 60)
    assert (await client.post(path + "/cancel", headers=auth(owner))).status_code == 409
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(Job)) == 1
        assert await db.scalar(select(func.count()).select_from(Delivery)) == 201
        assert (await db.get(EmailCampaign, campaign)).status == "sending"


async def test_discord_claim_suppressed_after_revocation(participants, sessions):
    client, owner, user, reserve, driver = participants
    announcement = dict(idempotency_key=generate_uuid(), approved=True, title="Testing ARC", message="Paddock",
                        audience="members", channels=["discord"])
    assert (await client.post("admin/notifications", headers=auth(owner), json=announcement)).json()["recipients"] == 1
    async with sessions() as db:
        person = await db.get(DriverProfile, driver.id)
        person.discord_server_member_verified = False
        await db.commit()
    token = await arc_token(client, owner)
    claim = await client.post("integrations/arc/notifications/claim", headers=token)
    assert claim.json() == {"delivery": None}
    async with sessions() as db:
        assert await db.scalar(select(Delivery.status)) == "suppressed"


async def test_public_verification_expiry_and_missing_relay(participants, sessions, monkeypatch):
    client, *_ = participants
    address = "runner@example.org"
    payload = {"email":address, "explicit_consent":True}
    async def relay(sender, **kw):
        return True, ""
    monkeypatch.setattr("app.api.v1.email_system.send_via_sender_config", relay)
    pending = (await client.post("public/email/subscribe", json=payload)).json()
    async with sessions() as db:
        sub = await db.scalar(select(NewsletterSubscriber).where(NewsletterSubscriber.email == address))
        sub.consent_timestamp = utc_now() - timedelta(hours=25)
        sender = await db.scalar(select(EmailSenderConfig))
        sender.is_active = False
        await db.commit()
    expired = await client.post("public/email/verify", json={"token": pending["dev_verification_token"]})
    assert expired.status_code == 404
    monkeypatch.setattr(get_settings(), "asrt_env", "production")
    assert (await client.post("public/email/subscribe", json=payload)).status_code == 503


async def test_all_worker_tasks_start_and_stop(sessions, monkeypatch):
    from app.worker import worker_loop

    monkeypatch.setattr(get_settings(), "steam_web_api_key", "")
    worker = asyncio.create_task(worker_loop(60))
    try:
        async def wait_for_workers():
            while True:
                async with sessions() as db:
                    rows = (await db.scalars(select(WorkerHeartbeat))).all()
                if len(rows) == 6:
                    return rows
                await asyncio.sleep(0.05)

        tasks = await asyncio.wait_for(wait_for_workers(), timeout=8)
        assert {r.status for r in tasks} == {"ok"}
        assert {r.task for r in tasks} == {
            "run_scheduled_publish_pass", "run_reminder_pass", "run_due_email_campaigns_pass",
            "run_email_pass", "run_staggered_simulator_sync_pass", "run_due_retailer_sync_pass",
        }
    finally:
        worker.cancel()
        with pytest.raises(asyncio.CancelledError):
            await worker


async def test_reminder_after_reschedule(participants, sessions):
    from app.models.racing import RacingEvent

    client, owner, user, *_ = participants
    event = await client.post("admin/racing/events", headers=auth(owner), json={
        "title": "Qualifying", "simulator": "acc", "max_entries": 2, "status": "registration_open",
        "starts_at": (utc_now() + timedelta(minutes=25)).isoformat(),
    })
    event_id = event.json()["id"]
    register = f"driver/events/{event_id}/register"
    assert (await client.post(register, headers=auth(user), json={})).json()["status"] == "registered"
    async with sessions() as db:
        assert await run_reminder_pass(db) == 1
        race = await db.get(RacingEvent, event_id)
        race.starts_at = utc_now() + timedelta(minutes=50)
        await db.commit()
        assert await run_reminder_pass(db) == 1
        assert await run_reminder_pass(db) == 0
    token = await arc_token(client, owner)
    claim = "integrations/arc/notifications/claim"
    for _ in range(2):
        assert (await client.post(claim, headers=token)).json()["delivery"]
    assert (await client.post(claim, headers=token)).json()["delivery"] is None
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(Delivery).where(
            Delivery.channel == "discord", Delivery.reason == "Race started or was rescheduled",
        )) == 1
