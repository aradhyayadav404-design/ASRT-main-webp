"""Owner-approved announcements, delivery history and scoped ARC handoff."""

import hashlib
from datetime import timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.integrations import require_service_token
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import require_roles
from app.models.base import utc_now
from app.models.drivers import DriverProfile
from app.models.email_system import EmailCampaign, EmailDeliveryLog, EmailSenderConfig
from app.models.notifications import NotificationDelivery as Delivery, NotificationJob as Job, WorkerHeartbeat
from app.models.racing import RacingEvent, racing_time_utc
from app.models.users import AdminAuditLog, ApiServiceToken, User
from app.services.delivery import claim_one, finish
from app.services.notifications import enqueue, is_member
from app.services.racing_eligibility import lock_racing_event

router = APIRouter(tags=["Notification delivery"])
owner_only = require_roles("owner")
arc_delivery = require_service_token("notifications:deliver")


class Announcement(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    idempotency_key: UUID
    approved: Literal[True]
    title: str = Field(min_length=2, max_length=160, pattern=r"^[^\n\r]+$")
    message: str = Field(min_length=2, max_length=1500)
    audience: Literal["members", "acc", "lmu", "iracing", "ac", "no_hesi", "sim_shepherd", "group", "event", "channel"]
    channels: list[Literal["portal", "email", "discord"]] = Field(min_length=1, max_length=3)
    event_id: UUID | None = None
    driver_ids: list[UUID] = Field(default_factory=list, max_length=100)
    channel_id: str | None = Field(default=None, pattern=r"^[0-9]{15,22}$")


@router.get("/admin/notifications/members")
async def find_members(
    q: str = Query(min_length=2, max_length=80), db: AsyncSession = Depends(get_db),
    _: User = Depends(owner_only),
):
    results = await db.execute(
        select(DriverProfile, User).join(User, User.id == DriverProfile.user_id)
        .where(DriverProfile.racing_name.icontains(q.strip(), autoescape=True), User.is_active.is_(True))
        .order_by(DriverProfile.racing_name).limit(100)
    )
    return [{"id": d.id, "name": d.racing_name} for d, u in results if is_member(u, d)][:25]


@router.post("/admin/notifications")
async def send_announcement(
    payload: Announcement, db: AsyncSession = Depends(get_db), owner: User = Depends(owner_only)
):
    key = f"owner:{owner.id}:{payload.idempotency_key}"
    fingerprint = hashlib.sha256(payload.model_dump_json().encode()).hexdigest()

    async def existing():
        previous = await db.scalar(select(Job).where(Job.idempotency_key == key))
        if previous and previous.request_hash != fingerprint:
            raise HTTPException(409, "This request ID was used for a different announcement.")
        return previous

    previous = await existing()
    if previous:
        return {"id": previous.id, "duplicate": True}
    if len(set(payload.channels)) != len(payload.channels):
        raise HTTPException(422, "Choose each channel once.")
    if (payload.audience == "group") != bool(payload.driver_ids):
        raise HTTPException(422, "Select the members for the group.")
    if (payload.audience == "event") != bool(payload.event_id):
        raise HTTPException(422, "Select a race to reach its registered drivers.")
    if (payload.audience == "channel") != bool(payload.channel_id) or (payload.channel_id and payload.channels != ["discord"]):
        raise HTTPException(422, "Discord channel posts require a separate announcement and channel ID.")
    if "discord" in payload.channels and not get_settings().discord_guild_id.strip():
        raise HTTPException(409, "Configure the official Discord server before requesting ARC delivery.")
    if payload.event_id:
        event = await lock_racing_event(db, str(payload.event_id))
        if not event or event.status in ("draft", "cancelled"):
            raise HTTPException(409, "Select a published race that has not been cancelled.")
    job = Job(
        idempotency_key=key, request_hash=fingerprint, audience=payload.audience,
        event_id=str(payload.event_id) if payload.event_id else None, channel_id=payload.channel_id,
        created_by=owner.id, title=payload.title, message=payload.message,
    )
    try:
        recipients = await enqueue(db, job, payload.channels, [str(d) for d in payload.driver_ids] or None)
        if not recipients:
            raise HTTPException(409, "No eligible recipients matched this audience.")
        db.add(AdminAuditLog(
            actor_user_id=owner.id, action="notifications.approve", resource_type="notification_job",
            resource_id=job.id, metadata_json={"channels": payload.channels, "recipients": recipients},
        ))
        await db.commit()
    except IntegrityError:
        await db.rollback()
        previous = await existing()
        if not previous:
            raise
        return {"id": previous.id, "duplicate": True}
    return {"id": job.id, "recipients": recipients, "duplicate": False}


@router.get("/admin/notifications")
async def notification_history(
    offset: int = Query(0, ge=0), db: AsyncSession = Depends(get_db), _: User = Depends(owner_only),
):
    summary = await db.execute(
        select(Delivery.status, func.count()).group_by(Delivery.status)
    )
    jobs = (await db.scalars(
        select(Job).order_by(Job.created_at.desc(), Job.id.desc()).offset(offset).limit(26)
    )).all()
    items = {
        job.id: {
            "id": job.id, "title": job.title, "audience": job.audience,
            "created_at": racing_time_utc(job.created_at), "deliveries": [],
        } for job in jobs[:25]
    }
    breakdown = await db.execute(
        select(Delivery.job_id, Delivery.channel, Delivery.status, Delivery.reason, func.count())
        .where(Delivery.job_id.in_(items.keys()))
        .group_by(Delivery.job_id, Delivery.channel, Delivery.status, Delivery.reason)
    )
    for job_id, channel, status, reason, count in breakdown:
        items[job_id]["deliveries"].append({"channel": channel, "status": status, "reason": reason, "count": count})
    sender_ready = await db.scalar(select(EmailSenderConfig.id).where(
        EmailSenderConfig.sender_key == "community_events", EmailSenderConfig.is_active.is_(True),
        EmailSenderConfig.is_verified.is_(True),
    ))
    tokens = await db.scalars(select(ApiServiceToken).where(
        ApiServiceToken.service_type == "arc_bot", ApiServiceToken.is_active.is_(True)
    ))
    last_poll = await db.scalar(select(func.max(AdminAuditLog.created_at)).where(
        AdminAuditLog.action == "notifications.arc.claim",
    ))
    workers = await db.scalars(select(WorkerHeartbeat).order_by(WorkerHeartbeat.task))
    now = utc_now()
    return {
        "workers": [
            {
                "task": w.task,
                "completed_at": racing_time_utc(w.completed_at),
                "status": "stale" if racing_time_utc(w.completed_at) + timedelta(seconds=3 * w.interval_seconds) < now else w.status,
                "processed": w.processed,
            }
            for w in workers
        ],
        "totals": dict(summary.all()), "jobs": list(items.values()), "more": len(jobs) > 25,
        "email_enabled": bool(sender_ready), "guild_configured": bool(get_settings().discord_guild_id.strip()),
        "arc_token": any(
            "notifications:deliver" in t.scopes_json and (not t.expires_at or racing_time_utc(t.expires_at) > utc_now())
            for t in tokens
        ),
        "last_claim_at": racing_time_utc(last_poll),
    }


@router.post("/admin/notifications/{job_id}/retry")
async def retry_failed(job_id: str, db: AsyncSession = Depends(get_db), owner: User = Depends(owner_only)):
    job = await db.get(Job, job_id)
    if not job:
        raise HTTPException(404, "Notification not found.")
    result = await db.execute(
        update(Delivery).where(Delivery.job_id == job.id, Delivery.status == "failed")
        .values(status="queued", attempts=0, reason="", due_at=utc_now())
    )
    if not result.rowcount:
        raise HTTPException(409, "No failed deliveries to retry.")
    if job.campaign_id:
        await db.execute(
            update(EmailCampaign).where(EmailCampaign.id == job.campaign_id)
            .values(status="sending", failed_count=EmailCampaign.failed_count - result.rowcount)
        )
        await db.execute(update(EmailDeliveryLog).where(
            EmailDeliveryLog.campaign_id == job.campaign_id, EmailDeliveryLog.status == "failed",
        ).values(status="queued", error_message="", attempt_count=0))
    db.add(AdminAuditLog(
        actor_user_id=owner.id, action="notifications.retry", resource_type="notification_job",
        resource_id=job.id, metadata_json={"count": result.rowcount},
    ))
    await db.commit()
    return {"queued": result.rowcount}


def arc_audit(db: AsyncSession, service: ApiServiceToken, action: str, item_id: str, **metadata) -> None:
    db.add(AdminAuditLog(
        action=f"notifications.arc.{action}", resource_type="notification_delivery",
        resource_id=item_id, metadata_json={"service_id": service.id, **metadata},
    ))


@router.post("/integrations/arc/notifications/claim")
async def claim_arc_delivery(
    service: ApiServiceToken = Depends(arc_delivery), db: AsyncSession = Depends(get_db),
):
    if service.service_type != "arc_bot":
        raise HTTPException(403, "An ARC delivery token is required.")
    claim = await claim_one(db, "discord")
    if not claim:
        return {"delivery": None}
    item, job, address = claim
    arc_audit(db, service, "claim", item.id, attempt=item.attempts)
    await db.commit()
    return {"delivery": {
        "id": item.id, "lease": item.lease, "lease_expires_at": racing_time_utc(item.due_at),
        "guild_id": job.guild_id, "destination": "channel" if job.channel_id else "dm",
        "destination_id": address, "title": job.title, "message": job.message, "event_id": job.event_id,
    }}


class Receipt(BaseModel):
    lease: UUID
    outcome: Literal["delivered", "retrying", "failed", "blocked"]
    message_id: str | None = Field(default=None, pattern=r"^[0-9]{15,22}$")


@router.post("/integrations/arc/notifications/{delivery_id}/ack")
async def acknowledge(
    delivery_id: str, payload: Receipt, service: ApiServiceToken = Depends(arc_delivery),
    db: AsyncSession = Depends(get_db),
):
    if service.service_type != "arc_bot":
        raise HTTPException(403, "An ARC delivery token is required.")
    if payload.outcome == "delivered" and not payload.message_id:
        raise HTTPException(422, "Include Discord's message ID after successful delivery.")
    reasons = {"delivered": "", "retrying": "Discord unavailable", "failed": "Discord rejected", "blocked": "Blocked by Discord"}
    item = await db.get(Delivery, delivery_id)
    status = "suppressed" if payload.outcome == "blocked" else payload.outcome
    if (not item or item.channel != "discord"
            or not await finish(db, item.id, str(payload.lease), status, reasons[payload.outcome])):
        raise HTTPException(409, "The delivery lease is invalid, expired or already acknowledged.")
    arc_audit(db, service, "ack", item.id, status=item.status, message_id=payload.message_id)
    await db.commit()
    return {"id": item.id, "status": item.status}
