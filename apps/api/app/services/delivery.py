"""Leased, bounded outbox consumers for email and the owner's independent ARC process."""

from datetime import timedelta
from html import escape

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.models.base import generate_uuid, utc_now
from app.models.cms import BrandSettings
from app.models.content import NewsletterSubscriber
from app.models.drivers import DriverProfile
from app.models.email_system import EmailCampaign, EmailDeliveryLog, EmailSenderConfig
from app.models.notifications import NotificationDelivery as Delivery, NotificationJob
from app.models.racing import EventEntry, RacingEvent, SEATED_ENTRY_STATUSES, racing_time_utc
from app.models.users import User
from app.services import email_service
from app.services.notifications import SIM_AUDIENCES, accepts_email, is_member, member_matches

MAX_ATTEMPTS = 5
LEASE_SECONDS = 180
WORK_STATES = ("queued", "retrying", "processing")


async def _can_deliver(db: AsyncSession, job: NotificationJob, item: Delivery) -> tuple[str, str]:
    """Resolve the actual address only at the last possible moment, rechecking current consent."""
    if racing_time_utc(job.created_at) < utc_now() - timedelta(hours=48):
        return "", "Message expired"
    if item.channel == "discord" and (not job.guild_id or job.guild_id != get_settings().discord_guild_id.strip()):
        return "", "Official Discord server changed"
    if job.channel_id:
        return job.channel_id, ""
    if job.audience == "pit_shop":
        enabled = await db.scalar(select(BrandSettings.pit_shop_public_enabled).where(BrandSettings.singleton_key == "primary"))
        if not enabled:
            return "", "Pit Shop is hidden"
    if item.driver_id:
        query = select(DriverProfile, User).join(User, User.id == DriverProfile.user_id).where(
            DriverProfile.id == item.driver_id, User.is_active.is_(True),
        )
        if job.audience in SIM_AUDIENCES:
            query = query.options(selectinload(DriverProfile.simulators))
        record = (await db.execute(query)).first()
        if not record:
            return "", "Account unavailable"
        driver, user = record
        if job.event_id:
            registration = (await db.execute(
                select(EventEntry, RacingEvent)
                .join(RacingEvent, EventEntry.event_id == RacingEvent.id)
                .where(EventEntry.event_id == job.event_id, EventEntry.driver_id == driver.id,
                       EventEntry.status.in_((*SEATED_ENTRY_STATUSES, "waitlist")))
            )).first()
            if not registration:
                return "", "Entry withdrawn"
            entry, event = registration
            if event.status == "draft" or (event.status == "cancelled") != (job.audience == "cancelled"):
                return "", "Race status changed"
            if job.audience in ("registered", "confirmed", "waitlist") and (
                entry.status != job.audience or not job.idempotency_key.endswith(":" + entry.id)
            ):
                return "", "Entry changed"
            if job.audience in ("event", "reminder") and entry.status not in SEATED_ENTRY_STATUSES:
                return "", "Seat unavailable"
            if job.audience == "reminder" and (
                not event.starts_at or racing_time_utc(event.starts_at) != racing_time_utc(job.starts_at)
                or racing_time_utc(event.starts_at) <= utc_now()
                or event.effective_status_at(utc_now()) not in ("registration_open", "upcoming")
            ):
                return "", "Race started or was rescheduled"
        elif not member_matches(job.audience, driver, user):
            return "", "Member no longer eligible"
        if item.channel == "discord":
            if not driver.discord_notify_enabled or not is_member(user, driver):
                return "", "Discord consent or membership changed"
            return driver.discord_user_id, ""
    if item.channel == "email" and item.subscriber_id:
        sub = await db.get(NewsletterSubscriber, item.subscriber_id)
        if accepts_email(sub, job.audience) and (not item.driver_id or sub.linked_driver_id == item.driver_id):
            return sub.email, ""
    return "", "Email consent changed"


async def _campaign_result(db: AsyncSession, job: NotificationJob, item: Delivery) -> None:
    if not job.campaign_id:
        return
    campaign = await db.scalar(
        select(EmailCampaign).where(EmailCampaign.id == job.campaign_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    statuses = {"delivered": "sent", "suppressed": "skipped_unsubscribed"}
    # Subscriber deletion sets the FK to NULL. Never update every deleted subscriber's log.
    if item.subscriber_id:
        await db.execute(update(EmailDeliveryLog).where(
            EmailDeliveryLog.campaign_id == job.campaign_id, EmailDeliveryLog.subscriber_id == item.subscriber_id
        ).values(
            status=statuses.get(item.status, item.status), attempt_count=item.attempts,
            error_message=item.reason, sent_at=utc_now() if item.status == "delivered" else None,
        ))
    if item.status == "delivered":
        campaign.sent_count += 1
    elif item.status in ("failed", "suppressed"):
        campaign.failed_count += 1
    if campaign.sent_count + campaign.failed_count == campaign.total_recipients:
        campaign.status = "sent" if not campaign.failed_count else "partial" if campaign.sent_count else "failed"
        if campaign.sent_count:
            campaign.sent_at = utc_now()


async def finish(db: AsyncSession, delivery_id: str, lease: str, outcome: str, reason: str = "") -> bool:
    """Only the current lease holder may acknowledge. Failed is the dead-letter state."""
    now = utc_now()
    item = await db.scalar(
        select(Delivery).where(Delivery.id == delivery_id, Delivery.lease == lease,
                               Delivery.status == "processing", Delivery.due_at > now)
        .execution_options(populate_existing=True)
    )
    if not item:
        return False
    status = "failed" if outcome == "retrying" and item.attempts >= MAX_ATTEMPTS else outcome
    updated = await db.execute(
        update(Delivery).where(Delivery.id == item.id, Delivery.lease == lease, Delivery.status == "processing")
        .values(status=status, reason=reason, lease=None, due_at=now + timedelta(seconds=60 * 2 ** (item.attempts - 1)))
    )
    if updated.rowcount != 1:
        return False
    await _campaign_result(db, await db.get(NotificationJob, item.job_id), item)
    return True


async def claim_one(db: AsyncSession, channel: str):
    """Claim a single item atomically on SQLite or PostgreSQL, including abandoned leases."""
    for _ in range(50):
        now = utc_now()
        ready = (Delivery.channel == channel, Delivery.status.in_(WORK_STATES), Delivery.due_at <= now)
        candidate = await db.scalar(select(Delivery.id).where(*ready).order_by(Delivery.due_at, Delivery.id).limit(1))
        if not candidate:
            return None
        lease = generate_uuid()
        result = await db.execute(
            update(Delivery).where(Delivery.id == candidate, *ready)
            .values(lease=lease, status="processing", attempts=Delivery.attempts + 1,
                    due_at=now + timedelta(seconds=LEASE_SECONDS))
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            await db.commit()
            continue
        item = await db.get(Delivery, candidate, populate_existing=True)
        job = await db.get(NotificationJob, item.job_id, populate_existing=True)
        address, reason = await _can_deliver(db, job, item)
        if reason or item.attempts > MAX_ATTEMPTS:
            await finish(db, item.id, lease, "suppressed" if reason else "failed", reason or "Worker lease expired")
            await db.commit()
            continue
        await db.commit()
        return item, job, address
    return None


async def _email(db: AsyncSession, item: Delivery, job: NotificationJob, address: str) -> tuple[bool, str]:
    sender_key = "pit_shop" if job.audience == "pit_shop" else "community_events"
    sender = await db.scalar(select(EmailSenderConfig).where(
        EmailSenderConfig.sender_key == sender_key, EmailSenderConfig.is_verified.is_(True),
        EmailSenderConfig.is_active.is_(True),
    ))
    if not sender:
        return False, "Sender unavailable"
    sub = await db.get(NewsletterSubscriber, item.subscriber_id)
    base = get_settings().frontend_url.rstrip("/")
    url = f"{base}/email/unsubscribe?token={sub.unsubscribe_token}"
    body = job.message
    html = ""
    if job.campaign_id:
        campaign = await db.get(EmailCampaign, job.campaign_id)
        body = campaign.body_text
        if campaign.body_html:
            html = campaign.body_html + f'<p><a href="{escape(url)}">Manage email preferences or unsubscribe</a></p>'
    if job.event_id:
        body += f"\n\n{base}/drivers/portal?tab=events&event={job.event_id}"
    await db.commit()  # Do not tie up a pool connection while waiting for the relay.
    success, _ = await email_service.send_via_sender_config(
        sender, to_email=address, subject=job.title,
        body_text=f"{body}\n\nManage email preferences or unsubscribe\n{url}", body_html=html,
    )
    return success, "" if success else "SMTP handoff failed"


async def run_email_pass(db: AsyncSession, batch_size: int = 20) -> int:
    count = 0
    for _ in range(batch_size):
        claimed = await claim_one(db, "email")
        if not claimed:
            break
        item, job, address = claimed
        delivery_id, lease = item.id, item.lease
        try:
            success, reason = await _email(db, item, job, address)
        except Exception:
            await db.rollback()
            success, reason = False, "Email provider unavailable"
        await finish(db, delivery_id, lease, "delivered" if success else "retrying", reason)
        await db.commit()
        count += 1
    return count
