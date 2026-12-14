from datetime import datetime, timedelta, timezone

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.core.security import create_access_token
from app.main import app
from app.models.drivers import DriverProfile
from app.models.racing import EventEntry
from app.models.users import AdminAuditLog, User
from app.worker import run_scheduled_publish_pass


def auth(user):
    return {"Authorization": "Bearer " + create_access_token(user.id, user.role)}


async def participants(label):
    async with AsyncSessionLocal() as db:
        owner = User(display_name=label + " Owner", role="owner")
        editor = User(display_name=label + " Editor", role="editor", permissions_json=["news:manage"])
        driver = User(display_name=label + " Driver", role="driver")
        db.add_all([owner, editor, driver])
        await db.commit()
        return owner, editor, driver


def client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test/api/v1/")


async def test_private_site_history_preview_publish_and_restore():
    owner, editor, _ = await participants("Editorial")
    async with client() as c:
        assert (await c.get("admin/studio/site")).status_code == 401
        assert (await c.get("admin/studio/site", headers=auth(editor))).status_code == 403
        assert (await c.get("admin/partners", headers=auth(editor))).status_code == 403
        assert (await c.get("admin/news", headers=auth(editor))).status_code == 200
        assert (await c.get("admin/studio/overview", headers=auth(owner))).status_code == 200
        original = (await c.get("admin/studio/site", headers=auth(owner))).json()
        draft = {**original, "copy": {**original["copy"], "headline": "Private site revision", "ac_label": "AC activity"}}
        assert (await c.post("admin/studio/draft?resource=site", headers=auth(owner), json=draft)).status_code == 200
        assert "Private site revision" not in (await c.get("public/home")).text
        assert (await c.get("admin/studio/history?resource=site", headers=auth(editor))).status_code == 403
        invalid = await c.put("admin/studio/site", headers=auth(owner), json={**draft, "logo_url": "javascript:alert()"})
        assert invalid.status_code == 422
        assert "Private site revision" not in (await c.get("public/home")).text
        saved = await c.put("admin/studio/site", headers=auth(owner), json=draft)
        assert saved.status_code == 200, saved.text
        assert "Private site revision" in (await c.get("public/home")).text
        history = await c.get("admin/studio/history?resource=site", headers=auth(owner))
        assert "no-store" in history.headers["cache-control"]
        assert history.json()[0]["content"] == original
        assert (await c.put("admin/studio/site", headers=auth(owner), json=original)).status_code == 200
        assert "Private site revision" not in (await c.get("public/home")).text


async def test_news_validation_schedule_archive_and_organisation_editing():
    owner, editor, _ = await participants("Newsroom")
    async with client() as c:
        article = await c.post("admin/news", headers=auth(editor), json={
            "title": "Official studio update", "body_markdown": "Approved news", "status": "draft",
        })
        assert article.status_code == 201, article.text
        url = "admin/news/" + article.json()["id"]
        public = "public/news/" + article.json()["slug"]
        assert (await c.get(public)).status_code == 404
        for invalid in ({"status":"bad"}, {"status":"scheduled"}, {"cover_image_url":"//untrusted"}):
            assert (await c.patch(url, headers=auth(editor), json=invalid)).status_code == 422
        dt = datetime.now(timezone.utc) - timedelta(minutes=1)
        result = await c.patch(url, headers=auth(editor), json={"status":"scheduled", "scheduled_publish_at":dt.isoformat()})
        assert result.status_code == 200 and (await c.get(public)).status_code == 404
        await run_scheduled_publish_pass()
        assert (await c.get(public)).json()["body_markdown"] == "Approved news"
        assert (await c.patch(url, headers=auth(editor), json={"status":"archived"})).status_code == 200
        assert (await c.get(public)).status_code == 404
        for kind in ("partners","collaborators","sponsors"):
            path = "admin/" + kind
            listing = await c.post(path, headers=auth(owner), json={"name":"Studio visibility test"})
            assert listing.status_code == 201
            detail = "public/" + kind + "/" + listing.json()["slug"]
            assert (await c.get(detail)).status_code == 404
            publication = await c.patch(path + "/" + listing.json()["id"], headers=auth(owner),
                                        json={"is_published":True,"description":"Visible","category_or_tier":"Tier A"})
            assert publication.status_code == 200, publication.text
            assert (await c.get(detail)).json()["category_label"] == "Tier A"


async def test_member_search_restrictions_and_scoped_arc_access():
    owner, editor, driver = await participants("UniqueRacer")
    now = datetime.now(timezone.utc)
    discord_id = "243857234782347823"
    async with AsyncSessionLocal() as db:
        profile = DriverProfile(user_id=driver.id, slug="unique-racer", racing_name="UniqueRacer",
                                steam_id_64="76561198098765432", steam_verified_at=now,
                                discord_user_id=discord_id, discord_server_member_verified=True,
                                discord_server_verified_at=now)
        db.add(profile)
        await db.commit()
    async with client() as c:
        members = "admin/studio/members?q=uniqueracer"
        assert (await c.get(members, headers=auth(editor))).status_code == 403
        info = await c.get(members, headers=auth(owner))
        assert info.json()["items"][0]["access"] == "verified_member"
        assert discord_id not in info.text and "steam_id_64" not in info.text
        token = (await c.post("integrations/admin/service-tokens", headers=auth(owner), json={
            "name":"Studio ARC test", "scopes":["drivers:read","registrations:read"],
        })).json()
        service = {"Authorization":"Bearer " + token["raw_token"]}
        assert (await c.get("integrations/arc/members/" + discord_id, headers=service)).json()["access"] == "verified_member"
        assert (await c.post("integrations/arc/discord-membership", headers=service, json={
            "discord_user_id":discord_id,"is_server_member":False})).status_code == 403
        url = "admin/racing/events"
        event = (await c.post(url, headers=auth(owner), json={
            "title":"Studio results race","simulator":"acc","status":"registration_open","max_entries":1,
        })).json()
        event_id = event["id"]
        async with AsyncSessionLocal() as db:
            entry = EventEntry(event_id=event_id, driver_id=profile.id, status="confirmed")
            db.add(entry)
            await db.commit()
        counts = await c.get(f"integrations/arc/events/{event_id}/registrations", headers=service)
        assert counts.json()["counts"] == {"confirmed":1}
        assert profile.id not in counts.text
        results = f"{url}/{event_id}/results"
        result = {"entry_id":entry.id, "position":1, "laps_completed":15}
        assert (await c.post(results, headers=auth(owner), json=result)).status_code == 409
        assert (await c.patch(f"{url}/{event_id}", headers=auth(owner), json={"status":"completed"})).status_code == 200
        assert (await c.post(results, headers=auth(owner), json=result)).status_code == 201
        assert (await c.post(results, headers=auth(owner), json=result)).status_code == 409
        assert (await c.delete("integrations/admin/service-tokens/" + token["id"], headers=auth(owner))).status_code == 200
        assert (await c.get("integrations/arc/members/" + discord_id, headers=service)).status_code == 401
        old_session = auth(driver)
        assert (await c.post(f"admin/users/{driver.id}/suspend", headers=auth(owner), json={"reason":"Review"})).status_code == 200
        assert (await c.post(f"admin/users/{driver.id}/reactivate", headers=auth(owner))).status_code == 200
        assert not (await c.get("auth/me",headers=old_session)).json()["authenticated"]
        async with AsyncSessionLocal() as db:
            assert await db.scalar(select(AdminAuditLog).where(AdminAuditLog.resource_id == token["id"],
                                   AdminAuditLog.action == "integrations.service_token.revoke"))


async def test_session_writes_reject_untrusted_browser_origins():
    owner, _, _ = await participants("Cookie")
    async with client() as c:
        c.cookies.set("asrt_session",create_access_token(owner.id, owner.role))
        res = await c.post("admin/studio/draft?resource=site", json={}, headers={"Origin":"https://untrusted.example"})
        assert res.status_code == 403

