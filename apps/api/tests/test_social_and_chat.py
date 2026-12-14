import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import json
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from starlette.types import Message

from app.api.v1 import driver_portal, social
from app.core import access_policy
from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.core.security import SESSION_COOKIE_NAME, create_access_token
from app.main import app
from app.models.drivers import DriverProfile
from app.models.social import DirectMessage
from app.models.users import AdminAuditLog, User


@pytest.fixture(autouse=True)
async def cleanup_social_accounts():
    # The test database is session-scoped. Keep social accounts out of later public counts and roster syncs.
    async with AsyncSessionLocal() as db:
        previous = set(await db.scalars(select(User.id)))
    yield
    async with AsyncSessionLocal() as db:
        created = set(await db.scalars(select(User.id))) - previous
        if created:
            await db.execute(delete(DriverProfile).where(DriverProfile.user_id.in_(created)))
            await db.execute(delete(User).where(User.id.in_(created)))
            await db.commit()


async def _make_driver(
    name: str, slug: str, *, verified: bool = True, discord_linked: bool = False
) -> tuple[str, str, str]:
    """Returns (user_id, driver_id, jwt_token)."""
    async with AsyncSessionLocal() as db:
        u = User(display_name=name, role="driver", is_active=True)
        db.add(u)
        await db.flush()
        now = datetime.now(timezone.utc)
        identity_number = UUID(u.id).int
        linked = discord_linked or verified
        d = DriverProfile(
            user_id=u.id,
            slug=slug,
            racing_name=name,
            is_public=True,
            profile_display_consent=True,
            onboarding_status="completed",
            approval_status="approved",
            steam_id_64=f"7656119{identity_number % 10**10:010d}",
            steam_verified_at=now,
            discord_user_id=f"916{identity_number % 10**15:015d}" if linked else None,
            discord_linked_at=now if linked else None,
            discord_server_member_verified=verified,
            discord_server_verified_at=now if verified else None,
        )
        db.add(d)
        await db.commit()
        return u.id, d.id, create_access_token(subject=u.id, role="driver")


async def _make_owner_token() -> str:
    async with AsyncSessionLocal() as db:
        owner = User(display_name="Social QA Owner", role="owner", is_active=True)
        db.add(owner)
        await db.commit()
        return create_access_token(subject=owner.id, role="owner")


@asynccontextmanager
async def _chat_socket(token: str | None = None, *, origin: str = "http://127.0.0.1:3000", query: bytes = b""):
    """Open the ASGI WebSocket on the same event loop as the SQLite fixtures."""
    incoming: asyncio.Queue[Message] = asyncio.Queue()
    outgoing: asyncio.Queue[Message] = asyncio.Queue()
    headers = [(b"host", b"127.0.0.1:8000"), (b"origin", origin.encode("ascii"))]
    if token:
        headers.append((b"cookie", f"{SESSION_COOKIE_NAME}={token}".encode("ascii")))
    scope = {
        "type": "websocket",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "scheme": "ws",
        "path": "/api/v1/social/ws",
        "raw_path": b"/api/v1/social/ws",
        "root_path": "",
        "query_string": query,
        "headers": headers,
        "client": ("127.0.0.1", 50501),
        "server": ("127.0.0.1", 8000),
        "subprotocols": [],
    }
    await incoming.put({"type": "websocket.connect"})
    task = asyncio.create_task(app(scope, incoming.get, outgoing.put))

    async def next_event() -> Message:
        return await asyncio.wait_for(outgoing.get(), timeout=3)

    try:
        yield next_event
    finally:
        await incoming.put({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(task, timeout=3)


@pytest.mark.asyncio
async def test_social_access_requires_verified_discord_membership():
    _, steam_driver, steam_token = await _make_driver(
        "Steam Only Social Tester", "social-steam-only", verified=False
    )
    _, linked_driver, linked_token = await _make_driver(
        "Discord Linked Social Tester", "social-discord-linked", verified=False, discord_linked=True
    )
    _, _, verified_token = await _make_driver("Verified Social Tester", "social-verified")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for path in ("friends", "conversations"):
            url = f"/api/v1/social/{path}"
            assert (await client.get(url)).status_code == 401
            assert (await client.get(url, headers={"Authorization": f"Bearer {verified_token}"})).status_code == 200

        for driver_id, token in ((steam_driver, steam_token), (linked_driver, linked_token)):
            headers = {"Authorization": f"Bearer {token}"}
            portal = await client.get("/api/v1/driver/dashboard", headers=headers)
            assert portal.status_code == 200
            assert portal.json()["profile"]["id"] == driver_id
            assert portal.json()["social_access"] is False
            for path in ("friends", "conversations"):
                response = await client.get(f"/api/v1/social/{path}", headers=headers)
                assert response.status_code == 403
                assert response.json()["detail"]["code"] == "discord_membership_required"

    for token, code in ((None, 4401), (steam_token, 4403), (linked_token, 4403)):
        async with _chat_socket(token) as next_event:
            close = await next_event()
            assert close["type"] == "websocket.close"
            assert close["code"] == code

    async with _chat_socket(verified_token, origin="https://example.com") as next_event:
        close = await next_event()
        assert close["type"] == "websocket.close"
        assert close["code"] == 4403

    async with _chat_socket(query=f"token={verified_token}".encode()) as next_event:
        assert (await next_event())["code"] == 4401


@pytest.mark.asyncio
async def test_logout_revokes_other_sessions_and_closes_chat(monkeypatch):
    monkeypatch.setattr(social, "SOCIAL_ACCESS_RECHECK_SECONDS", 0.01)
    user_id, _, token = await _make_driver("Logout check", "social-logout")
    other = create_access_token(subject=user_id, role="driver", expires_delta=timedelta(minutes=2))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        client.cookies.set(SESSION_COOKIE_NAME, token)
        async with _chat_socket(other) as next_event:
            assert (await next_event())["type"] == "websocket.accept"
            assert json.loads((await next_event())["text"])["type"] == "connected"
            res = await client.post("/api/v1/auth/logout")
            assert res.status_code == 200
            assert (await next_event())["code"] == 4401
        for stale in (token, other):
            result = await client.get("/api/v1/driver/dashboard", headers={"Authorization": f"Bearer {stale}"})
            assert result.status_code == 401


@pytest.mark.asyncio
async def test_profile_consent_withdrawal_hides_social_details():
    _, recipient, token = await _make_driver("Consent recipient", "consent-recipient")
    _, _, sender_token = await _make_driver("Consent sender", "consent-sender")
    _, unverified, _ = await _make_driver("Unverified recipient", "consent-unverified", verified=False)
    headers = {"Authorization": f"Bearer {sender_token}"}
    recipient_headers = {"Authorization": f"Bearer {token}"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        rejected = await client.post(f"/api/v1/social/friends/request/{unverified}", headers=headers)
        assert rejected.status_code == 404
        allowed = await client.post(f"/api/v1/social/friends/request/{recipient}", headers=headers)
        assert allowed.status_code == 201
        prefs = await client.patch("/api/v1/driver/privacy", headers=recipient_headers,
                                   json={"share_discord_with_members": True, "share_steam_with_members": True})
        assert prefs.status_code == 200
        hidden = await client.patch("/api/v1/driver/privacy", headers=recipient_headers,
                                    json={"profile_display_consent": False})
        assert hidden.status_code == 200
        assert not hidden.json()["is_public"]
        assert not hidden.json()["share_discord_with_members"]
        assert not hidden.json()["share_steam_with_members"]
        assert (await client.get("/api/v1/public/drivers/consent-recipient", headers=headers)).status_code == 404
        outgoing = (await client.get("/api/v1/social/friends", headers=headers)).json()["outgoing"]
        assert outgoing[0]["driver"]["racing_name"] == "Private driver"
        assert not outgoing[0]["driver"]["slug"]
        assert not outgoing[0]["driver"]["discord_username"]


@pytest.mark.asyncio
@pytest.mark.parametrize("membership_loss", ["expired", "revoked", "revoked_before_delivery"])
async def test_membership_loss_ends_access_to_existing_chat(monkeypatch, membership_loss):
    recheck_interval = 60 if membership_loss == "revoked_before_delivery" else 0.01
    monkeypatch.setattr(social, "SOCIAL_ACCESS_RECHECK_SECONDS", recheck_interval)
    _, recipient_id, recipient_token = await _make_driver(
        "Membership Loss Recipient", f"social-{membership_loss}-recipient"
    )
    _, sender_id, sender_token = await _make_driver(
        "Membership Loss Sender", f"social-{membership_loss}-sender"
    )
    recipient_headers = {"Authorization": f"Bearer {recipient_token}"}
    sender_headers = {"Authorization": f"Bearer {sender_token}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        friendship = await client.post(f"/api/v1/social/friends/request/{recipient_id}", headers=sender_headers)
        assert friendship.status_code == 201
        friendship_id = friendship.json()["friendship_id"]
        accepted = await client.post(f"/api/v1/social/friends/{friendship_id}/accept", headers=recipient_headers)
        assert accepted.status_code == 200
        portal = (await client.get("/api/v1/driver/dashboard", headers=recipient_headers)).json()
        assert portal["social_access"] is True
        assert "social" in {notification["category"] for notification in portal["notifications"]}
        thread = await client.post(f"/api/v1/social/conversations/with/{sender_id}", headers=recipient_headers)
        assert thread.status_code == 200
        messages_url = f"/api/v1/social/conversations/{thread.json()['conversation_id']}/messages"

        async with _chat_socket(recipient_token) as next_event:
            assert (await next_event())["type"] == "websocket.accept"
            assert json.loads((await next_event())["text"])["type"] == "connected"

            sent = await client.post(messages_url, headers=sender_headers, json={"body": "Ready for Monza?"})
            assert sent.status_code == 201
            delivered = json.loads((await next_event())["text"])
            assert delivered["type"] == "direct_message"
            assert delivered["message"]["body"] == "Ready for Monza?"

            if membership_loss == "expired":
                ttl_hours = max(1, get_settings().discord_membership_verification_ttl_hours)
                after_expiry = datetime.now(timezone.utc) + timedelta(hours=ttl_hours, seconds=1)

                class ExpiredMembershipClock(datetime):
                    @classmethod
                    def now(cls, tz=None):
                        return after_expiry.astimezone(tz)

                monkeypatch.setattr(access_policy, "datetime", ExpiredMembershipClock)
                monkeypatch.setattr(driver_portal, "datetime", ExpiredMembershipClock)
            else:
                async with AsyncSessionLocal() as db:
                    discord_id = await db.scalar(
                        select(DriverProfile.discord_user_id).where(DriverProfile.id == recipient_id)
                    )
                service = await client.post(
                    "/api/v1/integrations/admin/service-tokens",
                    headers={"Authorization": f"Bearer {await _make_owner_token()}"},
                    json={"name": "Chat Revocation Test", "service_type": "arc_bot", "scopes": ["drivers:verify"]},
                )
                assert service.status_code == 201
                revocation = await client.post(
                    "/api/v1/integrations/arc/discord-membership",
                    headers={"Authorization": f"Bearer {service.json()['raw_token']}"},
                    json={"discord_user_id": discord_id, "is_server_member": False},
                )
                assert revocation.status_code == 200

            if membership_loss == "revoked_before_delivery":
                message = await client.post(messages_url, headers=sender_headers, json={"body": "Grid is open"})
                assert message.status_code == 201

            # An open socket closes on the next idle check or before another private push.
            close = await next_event()
            assert close["type"] == "websocket.close"
            assert close["code"] == 4403

        for url in ("/api/v1/social/friends", "/api/v1/social/conversations", messages_url):
            assert (await client.get(url, headers=recipient_headers)).status_code == 403
        denied_send = await client.post(messages_url, headers=recipient_headers, json={"body": "See you there"})
        assert denied_send.status_code == 403
        portal = await client.get("/api/v1/driver/dashboard", headers=recipient_headers)
        assert portal.status_code == 200
        assert portal.json()["social_access"] is False
        assert "social" not in {notification["category"] for notification in portal.json()["notifications"]}
        exported = await client.get("/api/v1/driver/export", headers=recipient_headers)
        assert exported.status_code == 200
        assert "social" not in {notification["category"] for notification in exported.json()["notifications"]}

        async with _chat_socket(recipient_token) as next_event:
            close = await next_event()
            assert close["type"] == "websocket.close"
            assert close["code"] == 4403


@pytest.mark.asyncio
async def test_friends_private_chat_isolation_blocks_reports_and_deletion():
    _, drv_a, tok_a = await _make_driver("Driver Alpha", "social-alpha")
    _, drv_b, tok_b = await _make_driver("Driver Bravo", "social-bravo")
    _, drv_c, tok_c = await _make_driver("Driver Charlie", "social-charlie")
    owner_tok = await _make_owner_token()

    hdr_a = {"Authorization": f"Bearer {tok_a}"}
    hdr_b = {"Authorization": f"Bearer {tok_b}"}
    hdr_c = {"Authorization": f"Bearer {tok_c}"}
    hdr_owner = {"Authorization": f"Bearer {owner_tok}"}

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Self friend request rejected
        r_self = await client.post(f"/api/v1/social/friends/request/{drv_a}", headers=hdr_a)
        assert r_self.status_code == 400

        # 2. Non-friends cannot open private chat
        r_no_chat = await client.post(f"/api/v1/social/conversations/with/{drv_b}", headers=hdr_a)
        assert r_no_chat.status_code == 403

        # 3. Driver A sends friend request to Driver B
        r_req = await client.post(f"/api/v1/social/friends/request/{drv_b}", headers=hdr_a)
        assert r_req.status_code == 201
        fr_id = r_req.json()["friendship_id"]

        # 4. Duplicate friend request (same or reverse direction) rejected -> 409
        r_dup1 = await client.post(f"/api/v1/social/friends/request/{drv_b}", headers=hdr_a)
        assert r_dup1.status_code == 409
        r_dup2 = await client.post(f"/api/v1/social/friends/request/{drv_a}", headers=hdr_b)
        assert r_dup2.status_code == 409

        # 5. Driver B accepts -> both see each other in accepted friends
        r_acc = await client.post(f"/api/v1/social/friends/{fr_id}/accept", headers=hdr_b)
        assert r_acc.status_code == 200
        fa = (await client.get("/api/v1/social/friends", headers=hdr_a)).json()
        fb = (await client.get("/api/v1/social/friends", headers=hdr_b)).json()
        assert fa["counts"]["friends"] == 1
        assert fb["counts"]["friends"] == 1

        # 6. Open private 1-to-1 conversation & send message from A to B
        r_conv = await client.post(f"/api/v1/social/conversations/with/{drv_b}", headers=hdr_a)
        assert r_conv.status_code == 200
        conv_id = r_conv.json()["conversation_id"]

        r_msg1 = await client.post(
            f"/api/v1/social/conversations/{conv_id}/messages",
            headers=hdr_a,
            json={"body": "Hey Bravo, ready for Monza GT3? <script>alert(1)</script>"},
        )
        assert r_msg1.status_code == 201
        msg1_id = r_msg1.json()["id"]
        # HTML tags escaped
        assert "<script>" not in r_msg1.json()["body"]

        # 7. Unrelated 3rd driver (Charlie) STRICTLY blocked (403) from reading OR sending!
        r_c_read = await client.get(
            f"/api/v1/social/conversations/{conv_id}/messages", headers=hdr_c
        )
        assert r_c_read.status_code == 403
        r_c_send = await client.post(
            f"/api/v1/social/conversations/{conv_id}/messages",
            headers=hdr_c,
            json={"body": "Snooping!"},
        )
        assert r_c_send.status_code == 403

        # 8. Unread count for Driver B is 1, then clears to 0 after reading
        r_b_convs = await client.get("/api/v1/social/conversations", headers=hdr_b)
        assert r_b_convs.json()["total_unread"] == 1
        r_b_msgs = await client.get(
            f"/api/v1/social/conversations/{conv_id}/messages?mark_read=true", headers=hdr_b
        )
        assert r_b_msgs.status_code == 200
        assert len(r_b_msgs.json()["messages"]) == 1
        r_b_convs_after = await client.get("/api/v1/social/conversations", headers=hdr_b)
        assert r_b_convs_after.json()["total_unread"] == 0

        # 9. Driver B reports message -> Admin inspects reported message (audit logged!)
        r_rep = await client.post(
            "/api/v1/social/reports",
            headers=hdr_b,
            json={
                "reported_driver_id": drv_a,
                "message_id": msg1_id,
                "category": "message_abuse",
                "details": "Testing audited moderation inspection flow.",
            },
        )
        assert r_rep.status_code == 201
        report_id = r_rep.json()["report_id"]

        r_inspect = await client.get(
            f"/api/v1/admin/social/reports/{report_id}/reported-message",
            headers=hdr_owner,
        )
        assert r_inspect.status_code == 200
        assert "Monza GT3" in r_inspect.json()["body"]

        async with AsyncSessionLocal() as db:
            audit_row = (
                await db.execute(
                    select(AdminAuditLog).where(
                        AdminAuditLog.action == "admin.social.inspect_reported_message",
                        AdminAuditLog.resource_id == msg1_id,
                    )
                )
            ).scalar_one_or_none()
            assert audit_row is not None

        # 10. Sender deletes own message -> body scrubbed in DB
        r_del = await client.delete(f"/api/v1/social/messages/{msg1_id}", headers=hdr_a)
        assert r_del.status_code == 200
        async with AsyncSessionLocal() as db:
            msg_row = (
                await db.execute(select(DirectMessage).where(DirectMessage.id == msg1_id))
            ).scalar_one()
            assert msg_row.is_deleted is True
            assert msg_row.body == ""

        # 11. Decline & Cancel flows with Charlie
        r_ac_req = await client.post(f"/api/v1/social/friends/request/{drv_c}", headers=hdr_a)
        assert r_ac_req.status_code == 201
        ac_fr_id = r_ac_req.json()["friendship_id"]
        assert (
            await client.post(f"/api/v1/social/friends/{ac_fr_id}/cancel", headers=hdr_a)
        ).status_code == 200

        r_ac_req2 = await client.post(f"/api/v1/social/friends/request/{drv_c}", headers=hdr_a)
        assert r_ac_req2.status_code == 201
        ac_fr_id2 = r_ac_req2.json()["friendship_id"]
        assert (
            await client.post(f"/api/v1/social/friends/{ac_fr_id2}/decline", headers=hdr_c)
        ).status_code == 200

        # 12. Blocking severs friendship and blocks further contact & messaging
        r_blk = await client.post(
            f"/api/v1/social/blocks/{drv_a}",
            headers=hdr_b,
            json={"reason": "No further contact"},
        )
        assert r_blk.status_code == 201

        assert (
            await client.post(f"/api/v1/social/friends/request/{drv_b}", headers=hdr_a)
        ).status_code == 403
        assert (
            await client.post(
                f"/api/v1/social/conversations/{conv_id}/messages",
                headers=hdr_a,
                json={"body": "Should be blocked"},
            )
        ).status_code == 403
