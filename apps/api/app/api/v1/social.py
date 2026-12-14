"""
Website-Native ASRT Social System API:
- Friend requests (send, accept, decline, cancel, remove)
- Blocks & Abuse Reports (user or specific message)
- Private 1-to-1 Conversations & Direct Messages (strict participant-only isolation)
- Lightweight WebSocket real-time delivery + REST fallback
- Truthful Discord notification opt-in preferences
"""

import asyncio
from collections import defaultdict, deque
from datetime import datetime, timezone
import html
import logging
import time
from typing import Any

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    WebSocket,
    WebSocketDisconnect,
    WebSocketException,
    status,
)
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.access_policy import evaluate_access_context, is_steam_identity_verified, require_verified_member_access
from app.core.config import get_settings
from app.core.database import AsyncSessionLocal, get_db
from app.core.security import SESSION_COOKIE_NAME, decode_access_token, get_current_user
from app.models.drivers import DriverNotification, DriverProfile
from app.models.social import (
    Conversation,
    ConversationParticipant,
    DirectMessage,
    DriverBlock,
    Friendship,
    UserReport,
)
from app.models.users import User

router = APIRouter(prefix="/social", tags=["ASRT Social & Private Messaging"])
logger = logging.getLogger(__name__)
SOCIAL_ACCESS_RECHECK_SECONDS = 5.0


# ---------------------------------------------------------------------------
# Lightweight per-driver anti-spam sliding-window rate limiter
# ---------------------------------------------------------------------------
_ACTION_BUCKETS: dict[str, deque[float]] = defaultdict(deque)


def _check_driver_rate_limit(driver_id: str, action: str, max_hits: int, window_sec: int) -> None:
    key = f"{action}:{driver_id}"
    now = time.monotonic()
    bucket = _ACTION_BUCKETS[key]
    while bucket and (now - bucket[0]) > window_sec:
        bucket.popleft()
    if len(bucket) >= max_hits:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit reached for this social action. Please wait a moment and try again.",
        )
    bucket.append(now)


# ---------------------------------------------------------------------------
# Lightweight in-memory WebSocket connection manager (zero paid infra)
# ---------------------------------------------------------------------------
async def _socket_driver_id(websocket: WebSocket) -> str:
    origin = websocket.headers.get("origin")
    if origin is not None and origin not in get_settings().cors_origin_list:
        raise WebSocketException(code=4403)
    token = websocket.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        raise WebSocketException(code=4401)
    try:
        session = decode_access_token(token)
        user_id = session.get("sub")
    except HTTPException as exc:
        raise WebSocketException(code=4401) from exc
    if not user_id:
        raise WebSocketException(code=4401)

    try:
        async with asyncio.timeout(3), AsyncSessionLocal() as db:
            account = (await db.execute(
                select(User, DriverProfile)
                .outerjoin(DriverProfile, DriverProfile.user_id == User.id)
                .where(User.id == user_id)
            )).one_or_none()
    except (SQLAlchemyError, TimeoutError) as exc:
        logger.warning("Could not recheck ASRT social WebSocket access", exc_info=True)
        raise WebSocketException(code=1011) from exc

    if account is None or not account[0].is_active or account[0].session_version != session.get("version", 0):
        raise WebSocketException(code=4401)
    user, driver = account
    access = evaluate_access_context(user, driver, allow_staff_preview=False)
    if driver is None or access.state != "verified_member":
        raise WebSocketException(code=4403)
    return driver.id


class SocialConnection:
    def __init__(self, driver_id: str, websocket: WebSocket) -> None:
        self.driver_id = driver_id
        self.websocket = websocket
        self._outbound = asyncio.Lock()
        self._closed = False

    async def send_if_verified(self, event: dict[str, Any] | str | None = None) -> bool:
        """Recheck the session and database before any delivery, including idle checks."""
        async with self._outbound:
            if self._closed:
                return False
            try:
                if await _socket_driver_id(self.websocket) != self.driver_id:
                    raise WebSocketException(code=4403)
            except WebSocketException as exc:
                self._closed = True
                await self.websocket.close(code=exc.code)
                return False

            if isinstance(event, dict):
                await self.websocket.send_json(event)
            elif isinstance(event, str):
                await self.websocket.send_text(event)
            return True


class SocialConnectionManager:
    def __init__(self) -> None:
        self._connections: dict[str, set[SocialConnection]] = defaultdict(set)

    def connect(self, connection: SocialConnection) -> None:
        self._connections[connection.driver_id].add(connection)

    def disconnect(self, connection: SocialConnection) -> None:
        conns = self._connections.get(connection.driver_id)
        if conns:
            conns.discard(connection)
            if not conns:
                self._connections.pop(connection.driver_id, None)

    async def send_to_driver(self, driver_id: str, event: dict[str, Any]) -> None:
        for connection in list(self._connections.get(driver_id, ())):
            try:
                if await connection.send_if_verified(event):
                    continue
            except (WebSocketDisconnect, OSError, RuntimeError):
                pass
            self.disconnect(connection)


ws_manager = SocialConnectionManager()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def canonical_pair_key(driver_a: str, driver_b: str) -> str:
    lo, hi = sorted([driver_a, driver_b])
    return f"{lo}:{hi}"


def _driver_summary(driver: DriverProfile) -> dict[str, Any]:
    visible = driver.is_public and driver.profile_display_consent and driver.approval_status == "approved"
    return {
        "driver_id": driver.id,
        "slug": driver.slug if visible else "",
        "racing_name": driver.racing_name if visible else "Private driver",
        "avatar_url": (driver.approved_portrait_url or driver.avatar_url or "") if visible else "",
        "is_sim_shepherd": visible and driver.is_sim_shepherd,
        "steam_verified": visible and is_steam_identity_verified(driver),
        "discord_linked": visible and bool(driver.discord_user_id and driver.discord_linked_at),
        "discord_username": driver.discord_username if visible and driver.share_discord_with_members else None,
    }


async def _get_my_driver(user: User, db: AsyncSession) -> DriverProfile:
    drv = (
        await db.execute(select(DriverProfile).where(DriverProfile.user_id == user.id))
    ).scalar_one_or_none()
    await require_verified_member_access(evaluate_access_context(user, drv, allow_staff_preview=False))
    assert drv is not None  # Social access requires a verified driver profile.
    return drv


async def _is_blocked_between(db: AsyncSession, driver_a: str, driver_b: str) -> bool:
    row = (
        await db.execute(
            select(DriverBlock.id).where(
                or_(
                    and_(
                        DriverBlock.blocker_driver_id == driver_a,
                        DriverBlock.blocked_driver_id == driver_b,
                    ),
                    and_(
                        DriverBlock.blocker_driver_id == driver_b,
                        DriverBlock.blocked_driver_id == driver_a,
                    ),
                )
            )
        )
    ).scalar()
    return row is not None


async def _get_friendship(db: AsyncSession, driver_a: str, driver_b: str) -> Friendship | None:
    pkey = canonical_pair_key(driver_a, driver_b)
    return (
        await db.execute(select(Friendship).where(Friendship.pair_key == pkey))
    ).scalar_one_or_none()


def _sanitize_message_body(raw: str) -> str:
    cleaned = raw.strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Message body cannot be empty.")
    # Escape raw HTML angle brackets so no script/HTML injection can ever survive
    return html.escape(cleaned, quote=False)


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------
class BlockRequest(BaseModel):
    reason: str = Field(default="", max_length=240)


class ReportCreateRequest(BaseModel):
    reported_driver_id: str = Field(min_length=1, max_length=64)
    message_id: str | None = Field(default=None, max_length=64)
    category: str = Field(
        default="other", pattern=r"^(harassment|spam|impersonation|message_abuse|other)$"
    )
    details: str = Field(min_length=5, max_length=2000)


class DirectMessageCreateRequest(BaseModel):
    body: str = Field(min_length=1, max_length=2000)


class DiscordPreferenceUpdateRequest(BaseModel):
    discord_notify_enabled: bool


# ---------------------------------------------------------------------------
# Friends Endpoints
# ---------------------------------------------------------------------------
@router.get("/friends")
async def list_friends_and_requests(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    me = await _get_my_driver(user, db)
    rows = (
        await db.execute(
            select(Friendship).where(
                or_(
                    Friendship.requester_driver_id == me.id,
                    Friendship.addressee_driver_id == me.id,
                )
            )
        )
    ).scalars().all()

    other_ids: set[str] = set()
    for r in rows:
        other_ids.add(r.addressee_driver_id if r.requester_driver_id == me.id else r.requester_driver_id)

    blocks = (
        await db.execute(
            select(DriverBlock).where(DriverBlock.blocker_driver_id == me.id)
        )
    ).scalars().all()
    for b in blocks:
        other_ids.add(b.blocked_driver_id)

    drivers_map: dict[str, DriverProfile] = {}
    if other_ids:
        drv_rows = (
            await db.execute(select(DriverProfile).join(User, DriverProfile.user_id == User.id)
                             .where(DriverProfile.id.in_(other_ids), User.is_active.is_(True)))
        ).scalars().all()
        drivers_map = {d.id: d for d in drv_rows}

    accepted: list[dict[str, Any]] = []
    incoming: list[dict[str, Any]] = []
    outgoing: list[dict[str, Any]] = []

    for r in sorted(rows, key=lambda x: x.updated_at, reverse=True):
        other_id = r.addressee_driver_id if r.requester_driver_id == me.id else r.requester_driver_id
        other = drivers_map.get(other_id)
        if other is None:
            continue
        item = {
            "friendship_id": r.id,
            "status": r.status,
            "created_at": r.created_at.isoformat(),
            "responded_at": r.responded_at.isoformat() if r.responded_at else None,
            "driver": _driver_summary(other),
        }
        if r.status == "accepted":
            accepted.append(item)
        elif r.status == "pending":
            if r.addressee_driver_id == me.id:
                incoming.append(item)
            else:
                outgoing.append(item)

    blocked_list = [
        {
            "block_id": b.id,
            "blocked_at": b.created_at.isoformat(),
            "reason": b.reason,
            "driver": _driver_summary(drivers_map[b.blocked_driver_id]),
        }
        for b in blocks
        if b.blocked_driver_id in drivers_map
    ]

    return {
        "accepted": accepted,
        "incoming": incoming,
        "outgoing": outgoing,
        "blocked": blocked_list,
        "counts": {
            "friends": len(accepted),
            "incoming": len(incoming),
            "outgoing": len(outgoing),
            "blocked": len(blocked_list),
        },
    }


@router.post("/friends/request/{target_driver_id}", status_code=status.HTTP_201_CREATED)
async def send_friend_request(
    target_driver_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    me = await _get_my_driver(user, db)
    _check_driver_rate_limit(me.id, "friend_request", max_hits=20, window_sec=60)

    if target_driver_id == me.id:
        raise HTTPException(status_code=400, detail="You cannot send a friend request to yourself.")

    row = (await db.execute(
        select(DriverProfile, User).join(User, DriverProfile.user_id == User.id)
        .where(DriverProfile.id == target_driver_id, DriverProfile.is_public.is_(True),
               DriverProfile.profile_display_consent.is_(True), DriverProfile.approval_status == "approved")
    )).one_or_none()
    if row is None or evaluate_access_context(row.User, row.DriverProfile, allow_staff_preview=False).state != "verified_member":
        raise HTTPException(status_code=404, detail="Target driver not found.")
    target = row.DriverProfile

    if await _is_blocked_between(db, me.id, target.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Friend requests are unavailable because a block is active between these drivers.",
        )

    pkey = canonical_pair_key(me.id, target.id)
    existing = (
        await db.execute(select(Friendship).where(Friendship.pair_key == pkey).with_for_update())
    ).scalar_one_or_none()

    if existing is not None:
        if existing.status == "accepted":
            raise HTTPException(status_code=409, detail="You are already friends with this driver.")
        if existing.status == "pending":
            raise HTTPException(
                status_code=409,
                detail="A pending friend request already exists between you and this driver.",
            )
        # Re-open a previously declined or cancelled pair
        existing.requester_driver_id = me.id
        existing.addressee_driver_id = target.id
        existing.status = "pending"
        existing.responded_at = None
        friendship = existing
    else:
        friendship = Friendship(
            pair_key=pkey,
            requester_driver_id=me.id,
            addressee_driver_id=target.id,
            status="pending",
        )
        db.add(friendship)

    db.add(
        DriverNotification(
            driver_id=target.id,
            category="social",
            title="New friend request",
            message="A member sent you an ASRT friend request.",
            link_href="/drivers/portal?tab=friends",
        )
    )
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail="A friend request already exists.") from exc
    await db.refresh(friendship)
    await ws_manager.send_to_driver(
        target.id,
        {
            "type": "friend_request",
            "friendship_id": friendship.id,
            "from_driver": _driver_summary(me),
        },
    )
    return {
        "friendship_id": friendship.id,
        "status": friendship.status,
        "target_driver_id": target.id,
    }


@router.post("/friends/{friendship_id}/accept")
async def accept_friend_request(
    friendship_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    me = await _get_my_driver(user, db)
    fr = (
        await db.execute(select(Friendship).where(Friendship.id == friendship_id))
    ).scalar_one_or_none()
    if fr is None or fr.addressee_driver_id != me.id:
        raise HTTPException(status_code=404, detail="Incoming friend request not found.")
    if fr.status != "pending":
        raise HTTPException(status_code=400, detail=f"Cannot accept request in '{fr.status}' state.")
    if await _is_blocked_between(db, fr.requester_driver_id, me.id):
        raise HTTPException(status_code=403, detail="Cannot accept request while a block is active.")

    fr.status = "accepted"
    fr.responded_at = datetime.now(timezone.utc)
    db.add(
        DriverNotification(
            driver_id=fr.requester_driver_id,
            category="social",
            title="Friend request accepted",
            message="You can now message your new ASRT friend privately.",
            link_href="/drivers/portal#chat",
        )
    )
    await db.commit()
    await ws_manager.send_to_driver(
        fr.requester_driver_id,
        {"type": "friend_accepted", "friendship_id": fr.id, "by_driver": _driver_summary(me)},
    )
    return {"friendship_id": fr.id, "status": "accepted"}


@router.post("/friends/{friendship_id}/decline")
async def decline_friend_request(
    friendship_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    me = await _get_my_driver(user, db)
    fr = (
        await db.execute(select(Friendship).where(Friendship.id == friendship_id))
    ).scalar_one_or_none()
    if fr is None or fr.addressee_driver_id != me.id or fr.status != "pending":
        raise HTTPException(status_code=404, detail="Pending incoming friend request not found.")
    fr.status = "declined"
    fr.responded_at = datetime.now(timezone.utc)
    await db.commit()
    return {"friendship_id": fr.id, "status": "declined"}


@router.post("/friends/{friendship_id}/cancel")
async def cancel_friend_request(
    friendship_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    me = await _get_my_driver(user, db)
    fr = (
        await db.execute(select(Friendship).where(Friendship.id == friendship_id))
    ).scalar_one_or_none()
    if fr is None or fr.requester_driver_id != me.id or fr.status != "pending":
        raise HTTPException(status_code=404, detail="Pending outgoing friend request not found.")
    fr.status = "cancelled"
    fr.responded_at = datetime.now(timezone.utc)
    await db.commit()
    return {"friendship_id": fr.id, "status": "cancelled"}


@router.delete("/friends/{target_driver_id}")
async def remove_friend(
    target_driver_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    me = await _get_my_driver(user, db)
    fr = await _get_friendship(db, me.id, target_driver_id)
    if fr is None or fr.status != "accepted":
        raise HTTPException(status_code=404, detail="Active friendship not found.")
    await db.delete(fr)
    await db.commit()
    return {"status": "removed", "target_driver_id": target_driver_id}


# ---------------------------------------------------------------------------
# Block & Report Endpoints
# ---------------------------------------------------------------------------
@router.post("/blocks/{target_driver_id}", status_code=status.HTTP_201_CREATED)
async def block_driver(
    target_driver_id: str,
    payload: BlockRequest | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    me = await _get_my_driver(user, db)
    if target_driver_id == me.id:
        raise HTTPException(status_code=400, detail="You cannot block yourself.")

    target = (
        await db.execute(select(DriverProfile).where(DriverProfile.id == target_driver_id))
    ).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="Target driver not found.")

    existing = (
        await db.execute(
            select(DriverBlock).where(
                DriverBlock.blocker_driver_id == me.id,
                DriverBlock.blocked_driver_id == target.id,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        db.add(
            DriverBlock(
                blocker_driver_id=me.id,
                blocked_driver_id=target.id,
                reason=(payload.reason.strip() if payload else ""),
            )
        )

    # Immediately sever any pending or accepted friendship between the pair
    fr = await _get_friendship(db, me.id, target.id)
    if fr is not None:
        await db.delete(fr)

    await db.commit()
    return {"status": "blocked", "target_driver_id": target.id}


@router.delete("/blocks/{target_driver_id}")
async def unblock_driver(
    target_driver_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    me = await _get_my_driver(user, db)
    blk = (
        await db.execute(
            select(DriverBlock).where(
                DriverBlock.blocker_driver_id == me.id,
                DriverBlock.blocked_driver_id == target_driver_id,
            )
        )
    ).scalar_one_or_none()
    if blk is None:
        raise HTTPException(status_code=404, detail="Block record not found.")
    await db.delete(blk)
    await db.commit()
    return {"status": "unblocked", "target_driver_id": target_driver_id}


@router.post("/reports", status_code=status.HTTP_201_CREATED)
async def submit_user_or_message_report(
    payload: ReportCreateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    me = await _get_my_driver(user, db)
    _check_driver_rate_limit(me.id, "report", max_hits=10, window_sec=300)

    if payload.reported_driver_id == me.id:
        raise HTTPException(status_code=400, detail="You cannot report yourself.")

    target = (
        await db.execute(
            select(DriverProfile).where(DriverProfile.id == payload.reported_driver_id)
        )
    ).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="Reported driver not found.")

    verified_message_id: str | None = None
    if payload.message_id:
        msg = (
            await db.execute(
                select(DirectMessage).where(DirectMessage.id == payload.message_id)
            )
        ).scalar_one_or_none()
        if msg is None:
            raise HTTPException(status_code=404, detail="Reported message not found.")
        if msg.sender_driver_id != target.id:
            raise HTTPException(status_code=400, detail="The reported driver did not send this message.")
        # Reporter must be a participant in that conversation
        part = (
            await db.execute(
                select(ConversationParticipant.id).where(
                    ConversationParticipant.conversation_id == msg.conversation_id,
                    ConversationParticipant.driver_id == me.id,
                )
            )
        ).scalar_one_or_none()
        if part is None:
            raise HTTPException(
                status_code=403, detail="You can only report messages in your own conversations."
            )
        msg.is_reported = True
        verified_message_id = msg.id

    report = UserReport(
        reporter_driver_id=me.id,
        reported_driver_id=target.id,
        message_id=verified_message_id,
        category=payload.category,
        details=payload.details.strip(),
        status="open",
    )
    db.add(report)
    await db.commit()
    await db.refresh(report)
    return {
        "report_id": report.id,
        "status": report.status,
        "message": "Your abuse report has been logged for ASRT moderation review.",
    }


# ---------------------------------------------------------------------------
# Private 1-to-1 Conversations & Direct Messages (Strict Participant Isolation)
# ---------------------------------------------------------------------------
async def _require_participant(
    db: AsyncSession, conversation_id: str, driver_id: str
) -> tuple[Conversation, ConversationParticipant, ConversationParticipant]:
    conv = (
        await db.execute(
            select(Conversation)
            .options(selectinload(Conversation.participants))
            .where(Conversation.id == conversation_id)
        )
    ).scalar_one_or_none()
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    my_part = next((p for p in conv.participants if p.driver_id == driver_id), None)
    if my_part is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied: you are not a participant in this private conversation.",
        )
    other_part = next((p for p in conv.participants if p.driver_id != driver_id), None)
    if other_part is None:
        raise HTTPException(status_code=404, detail="Conversation counterpart unavailable.")
    return conv, my_part, other_part


@router.get("/conversations")
async def list_conversations(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    me = await _get_my_driver(user, db)
    my_parts = (
        await db.execute(
            select(ConversationParticipant).where(ConversationParticipant.driver_id == me.id)
        )
    ).scalars().all()
    if not my_parts:
        return {"conversations": [], "total_unread": 0}

    conv_ids = [p.conversation_id for p in my_parts]
    convs = (
        await db.execute(
            select(Conversation)
            .options(selectinload(Conversation.participants))
            .where(Conversation.id.in_(conv_ids))
            .order_by(Conversation.last_message_at.desc().nullslast(), Conversation.created_at.desc())
        )
    ).scalars().all()

    other_ids = {
        p.driver_id for c in convs for p in c.participants if p.driver_id != me.id
    }
    drivers_map: dict[str, DriverProfile] = {}
    if other_ids:
        rows = (
            await db.execute(select(DriverProfile).join(User, DriverProfile.user_id == User.id)
                             .where(DriverProfile.id.in_(other_ids), User.is_active.is_(True)))
        ).scalars().all()
        drivers_map = {d.id: d for d in rows}

    results: list[dict[str, Any]] = []
    total_unread = 0

    for conv in convs:
        my_part = next((p for p in conv.participants if p.driver_id == me.id), None)
        other_part = next((p for p in conv.participants if p.driver_id != me.id), None)
        if my_part is None or other_part is None or other_part.driver_id not in drivers_map:
            continue

        last_msg = (
            await db.execute(
                select(DirectMessage)
                .where(DirectMessage.conversation_id == conv.id)
                .order_by(DirectMessage.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

        unread_query = select(func.count(DirectMessage.id)).where(
            DirectMessage.conversation_id == conv.id,
            DirectMessage.sender_driver_id != me.id,
            DirectMessage.is_deleted.is_(False),
        )
        if my_part.last_read_at is not None:
            unread_query = unread_query.where(DirectMessage.created_at > my_part.last_read_at)
        unread_count = await db.scalar(unread_query) or 0
        total_unread += unread_count

        fr = await _get_friendship(db, me.id, other_part.driver_id)
        blocked = await _is_blocked_between(db, me.id, other_part.driver_id)

        results.append(
            {
                "conversation_id": conv.id,
                "other_driver": _driver_summary(drivers_map[other_part.driver_id]),
                "can_send": bool(fr and fr.status == "accepted" and not blocked),
                "is_blocked": blocked,
                "unread_count": unread_count,
                "last_message_at": conv.last_message_at.isoformat() if conv.last_message_at else None,
                "last_message_preview": (
                    "[Message deleted]"
                    if (last_msg and last_msg.is_deleted)
                    else (last_msg.body[:120] if last_msg else "")
                ),
            }
        )

    return {"conversations": results, "total_unread": total_unread}


@router.post("/conversations/with/{target_driver_id}")
async def open_or_create_conversation(
    target_driver_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    me = await _get_my_driver(user, db)
    if target_driver_id == me.id:
        raise HTTPException(status_code=400, detail="Cannot start a conversation with yourself.")

    if await _is_blocked_between(db, me.id, target_driver_id):
        raise HTTPException(status_code=403, detail="Messaging is blocked between these drivers.")

    fr = await _get_friendship(db, me.id, target_driver_id)
    if fr is None or fr.status != "accepted":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Private messaging is only available between accepted ASRT friends.",
        )

    pkey = canonical_pair_key(me.id, target_driver_id)
    conv = (
        await db.execute(select(Conversation).where(Conversation.pair_key == pkey))
    ).scalar_one_or_none()
    if conv is None:
        conv = Conversation(pair_key=pkey)
        db.add(conv)
        await db.flush()
        db.add(ConversationParticipant(conversation_id=conv.id, driver_id=me.id))
        db.add(ConversationParticipant(conversation_id=conv.id, driver_id=target_driver_id))
        await db.commit()
        await db.refresh(conv)

    return {"conversation_id": conv.id, "pair_key": conv.pair_key}


@router.get("/conversations/{conversation_id}/messages")
async def list_conversation_messages(
    conversation_id: str,
    limit: int = Query(default=40, ge=1, le=100),
    before_id: str | None = Query(default=None),
    mark_read: bool = Query(default=False),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    me = await _get_my_driver(user, db)
    conv, my_part, other_part = await _require_participant(db, conversation_id, me.id)

    query = select(DirectMessage).where(DirectMessage.conversation_id == conv.id)
    if before_id:
        pivot = (
            await db.execute(
                select(DirectMessage.created_at).where(
                    DirectMessage.id == before_id,
                    DirectMessage.conversation_id == conv.id,
                )
            )
        ).scalar_one_or_none()
        if pivot is None:
            raise HTTPException(status_code=404, detail="Message cursor not found.")
        query = query.where(or_(
            DirectMessage.created_at < pivot,
            and_(DirectMessage.created_at == pivot, DirectMessage.id < before_id),
        ))

    rows = (
        await db.execute(query.order_by(DirectMessage.created_at.desc(), DirectMessage.id.desc()).limit(limit + 1))
    ).scalars().all()
    has_older = len(rows) > limit
    rows = list(reversed(rows[:limit]))

    if mark_read and not before_id and rows:
        my_part.last_read_at = rows[-1].created_at
        await db.commit()

    return {
        "conversation_id": conv.id,
        "other_driver_id": other_part.driver_id,
        "has_older": has_older,
        "messages": [
            {
                "id": m.id,
                "conversation_id": m.conversation_id,
                "sender_driver_id": m.sender_driver_id,
                "is_mine": m.sender_driver_id == me.id,
                "read": bool(m.sender_driver_id == me.id and other_part.last_read_at and m.created_at <= other_part.last_read_at),
                "body": "" if m.is_deleted else m.body,
                "is_deleted": m.is_deleted,
                "is_reported": m.is_reported,
                "created_at": m.created_at.isoformat(),
            }
            for m in rows
        ],
    }


@router.post("/conversations/{conversation_id}/messages", status_code=status.HTTP_201_CREATED)
async def send_direct_message(
    conversation_id: str,
    payload: DirectMessageCreateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    me = await _get_my_driver(user, db)
    _check_driver_rate_limit(me.id, "direct_message", max_hits=30, window_sec=60)

    conv, my_part, other_part = await _require_participant(db, conversation_id, me.id)
    if await _is_blocked_between(db, me.id, other_part.driver_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot send messages because a block is active.",
        )

    fr = await _get_friendship(db, me.id, other_part.driver_id)
    if fr is None or fr.status != "accepted":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Messaging requires an active accepted friendship.",
        )

    sanitized_body = _sanitize_message_body(payload.body)
    now = datetime.now(timezone.utc)
    msg = DirectMessage(
        conversation_id=conv.id,
        sender_driver_id=me.id,
        body=sanitized_body,
    )
    db.add(msg)
    conv.last_message_at = now
    my_part.last_read_at = now
    await db.commit()
    await db.refresh(msg)

    event_payload = {
        "type": "direct_message",
        "conversation_id": conv.id,
        "message": {
            "id": msg.id,
            "conversation_id": msg.conversation_id,
            "sender_driver_id": msg.sender_driver_id,
            "body": msg.body,
            "is_deleted": False,
            "is_reported": False,
            "created_at": msg.created_at.isoformat(),
        },
    }
    await ws_manager.send_to_driver(other_part.driver_id, event_payload)

    return {
        "id": msg.id,
        "conversation_id": conv.id,
        "sender_driver_id": me.id,
        "is_mine": True,
        "body": msg.body,
        "is_deleted": False,
        "created_at": msg.created_at.isoformat(),
    }


@router.post("/conversations/{conversation_id}/read")
async def mark_conversation_read(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    me = await _get_my_driver(user, db)
    _conv, my_part, _other = await _require_participant(db, conversation_id, me.id)
    my_part.last_read_at = datetime.now(timezone.utc)
    await db.commit()
    return {"status": "read", "conversation_id": conversation_id}


@router.delete("/messages/{message_id}")
async def delete_own_message(
    message_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    me = await _get_my_driver(user, db)
    msg = (
        await db.execute(select(DirectMessage).where(DirectMessage.id == message_id))
    ).scalar_one_or_none()
    if msg is None:
        raise HTTPException(status_code=404, detail="Message not found.")
    if msg.sender_driver_id != me.id:
        raise HTTPException(status_code=403, detail="You can only delete your own messages.")

    # Scrub message content cleanly so deleted private text is not retained
    msg.is_deleted = True
    msg.body = ""
    msg.deleted_at = datetime.now(timezone.utc)
    await db.commit()
    return {"status": "deleted", "message_id": msg.id}


@router.patch("/discord-preferences")
async def update_discord_preferences(
    payload: DiscordPreferenceUpdateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    me = await _get_my_driver(user, db)
    me.discord_notify_enabled = payload.discord_notify_enabled
    await db.commit()
    return {
        "discord_notify_enabled": me.discord_notify_enabled,
        "note": (
            "Opt-in saved for future ARC Discord notifications. "
            "ASRT website messaging works independently without Discord."
        ),
    }


# ---------------------------------------------------------------------------
# Lightweight WebSocket Live Messaging Endpoint (session cookie only)
# ---------------------------------------------------------------------------
@router.websocket("/ws")
async def social_websocket(websocket: WebSocket):
    try:
        driver_id = await _socket_driver_id(websocket)
    except WebSocketException as exc:
        await websocket.close(code=exc.code)
        return

    await websocket.accept()
    connection = SocialConnection(driver_id, websocket)
    try:
        if not await connection.send_if_verified({"type": "connected", "driver_id": driver_id}):
            return
        ws_manager.connect(connection)
        next_check = time.monotonic() + SOCIAL_ACCESS_RECHECK_SECONDS
        while True:
            remaining = next_check - time.monotonic()
            if remaining <= 0:
                if not await connection.send_if_verified():
                    return
                next_check = time.monotonic() + SOCIAL_ACCESS_RECHECK_SECONDS
                continue
            try:
                data = await asyncio.wait_for(websocket.receive_text(), timeout=remaining)
            except TimeoutError:
                continue
            if data == "ping" and not await connection.send_if_verified("pong"):
                return
    except (WebSocketDisconnect, OSError, RuntimeError):
        pass
    finally:
        ws_manager.disconnect(connection)
