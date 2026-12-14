"""Queue messages in the same transaction as the underlying race, campaign or owner action."""

from collections.abc import Iterable
from datetime import timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.access_policy import evaluate_access_context
from app.core.config import get_settings
from app.models.base import generate_uuid, utc_now
from app.models.content import NewsletterSubscriber
from app.models.drivers import DriverNotification, DriverProfile
from app.models.email_system import EmailCampaign, EmailDeliveryLog
from app.models.notifications import DriverEmailChallenge, NotificationDelivery, NotificationJob
from app.models.racing import EventEntry, RacingEvent, SEATED_ENTRY_STATUSES, racing_time_utc
from app.models.users import User
from app.services.racing_eligibility import lock_racing_event
from app.services.sim_sync import is_eligible_for_directory

SIM_AUDIENCES = ("acc", "lmu", "iracing", "ac", "no_hesi")
EVENT_CHANNELS = ("portal", "discord", "email")


def is_member(user: User, driver: DriverProfile) -> bool:
    return evaluate_access_context(user, driver, allow_staff_preview=False).state == "verified_member"


def member_matches(audience: str, driver: DriverProfile, user: User) -> bool:
    if not is_member(user, driver):
        return False
    if audience in SIM_AUDIENCES:
        return any(is_eligible_for_directory(sim, audience) for sim in driver.simulators)
    if audience == "sim_shepherd":
        return driver.is_sim_shepherd
    return audience in ("members", "group")


def accepts_email(sub: NewsletterSubscriber | None, sender_key: str) -> bool:
    return bool(
        sub and sub.consent_given and sub.is_verified and not sub.unsubscribed_at
        and (sub.subscribed_pit_shop if sender_key == "pit_shop" else sub.subscribed_community_events)
    )


async def enqueue(
    db: AsyncSession,
    job: NotificationJob,
    channels: Iterable[str] = EVENT_CHANNELS,
    driver_ids: Iterable[str] | None = None,
) -> int:
    """Persist one delivery per requested recipient/channel. Never perform remote IO in this transaction."""
    guild = get_settings().discord_guild_id.strip()
    if "discord" in channels:
        job.guild_id = guild or None
    if job.channel_id:
        db.add(job)
        await db.flush()
        db.add(NotificationDelivery(job_id=job.id, channel="discord", recipient_key=job.channel_id))
        return 1

    query = (
        select(DriverProfile, User, NewsletterSubscriber)
        .join(User, User.id == DriverProfile.user_id)
        .outerjoin(NewsletterSubscriber, NewsletterSubscriber.linked_driver_id == DriverProfile.id)
        .where(User.is_active.is_(True))
    )
    if driver_ids is not None:
        query = query.where(DriverProfile.id.in_(driver_ids))
    if job.audience in SIM_AUDIENCES:
        query = query.options(selectinload(DriverProfile.simulators))
    if job.audience == "event":
        query = query.where(DriverProfile.id.in_(
            select(EventEntry.driver_id).where(
                EventEntry.event_id == job.event_id, EventEntry.status.in_(SEATED_ENTRY_STATUSES)
            )
        ))
    seen = set()
    for driver, user, sub in await db.execute(query):
        if not job.event_id and not member_matches(job.audience, driver, user):
            continue
        if driver.id in seen:
            continue
        if not seen:
            db.add(job)
            await db.flush()
        seen.add(driver.id)
        for channel in channels:
            delivery = NotificationDelivery(
                job_id=job.id, recipient_key=driver.id, driver_id=driver.id, channel=channel,
            )
            if channel == "portal":
                db.add(DriverNotification(
                    driver_id=driver.id,
                    # Reuse the member-only access gate when showing community announcements.
                    category="racing" if job.event_id else "social",
                    title=job.title,
                    message=job.message,
                    link_href=f"/drivers/portal?tab=events&event={job.event_id}" if job.event_id else "",
                ))
                delivery.status = "delivered"
            elif channel == "email":
                if accepts_email(sub, "community_events"):
                    delivery.subscriber_id = sub.id
                else:
                    delivery.status, delivery.reason = "suppressed", "No verified community email opt-in"
            elif channel == "discord":
                if not driver.discord_notify_enabled or not is_member(user, driver):
                    delivery.status, delivery.reason = "suppressed", "No current membership or Discord opt-in"
                elif not guild:
                    delivery.status, delivery.reason = "suppressed", "Official Discord server is unconfigured"
            db.add(delivery)
    return len(seen)


async def race_notice(
    db: AsyncSession, event: RacingEvent, drivers: Iterable[str], *,
    audience: str, title: str, message: str, key: str | None = None,
) -> int:
    return await enqueue(db, NotificationJob(
        idempotency_key=f"{audience}:{key or generate_uuid()}",
        audience=audience, event_id=event.id, starts_at=event.starts_at,
        title=title, message=message,
    ), driver_ids=drivers)


async def remind_entrants(db: AsyncSession, event: RacingEvent) -> int:
    """The caller must hold the race lock. Manual and automatic reminders share this guard."""
    starts_at = racing_time_utc(event.starts_at)
    now = utc_now()
    if not starts_at or starts_at <= now or event.effective_status_at(now) not in {"upcoming", "registration_open"}:
        return 0
    title = "Race reminder"
    existing = (
        select(NotificationDelivery.driver_id)
        .join(NotificationJob, NotificationDelivery.job_id == NotificationJob.id)
        .where(
            NotificationJob.event_id == event.id, NotificationJob.audience == "reminder",
            NotificationJob.starts_at == starts_at, NotificationDelivery.channel == "portal",
            NotificationDelivery.driver_id.is_not(None),
        )
    )
    drivers = (await db.scalars(
        select(EventEntry.driver_id).where(
            EventEntry.event_id == event.id,
            EventEntry.status.in_(SEATED_ENTRY_STATUSES),
            EventEntry.driver_id.not_in(existing),
        ).distinct()
    )).all()
    if not drivers:
        return 0
    return await race_notice(
        db, event, drivers, audience="reminder", title=title,
        message=f"{event.title} starts on {starts_at:%d %b %Y at %H:%M UTC}.",
    )


async def run_reminder_pass(db: AsyncSession) -> int:
    now = utc_now()
    cutoff = now + timedelta(hours=1)
    await db.execute(delete(DriverEmailChallenge).where(DriverEmailChallenge.expires_at <= now))
    events = (await db.scalars(
        select(RacingEvent.id).where(
            RacingEvent.starts_at > now, RacingEvent.starts_at <= cutoff,
            RacingEvent.status.in_(("registration_open", "scheduled", "upcoming")),
        ).order_by(RacingEvent.starts_at)
    )).all()
    await db.commit()
    count = 0
    for event_id in events:
        event = await lock_racing_event(db, event_id)
        if event and event.starts_at and racing_time_utc(event.starts_at) <= cutoff:
            count += await remind_entrants(db, event)
        await db.commit()
    return count


async def queue_campaign(db: AsyncSession, campaign: EmailCampaign) -> None:
    """Atomically transition approved campaigns to the shared durable email queue."""
    sender = campaign.sender_key
    pit_shop = sender == "pit_shop"
    category = "pit_shop_verified" if pit_shop else "community_verified"
    if campaign.audience_filter not in (category, "all_verified"):
        raise ValueError("Choose an audience matching this sender's consent category.")
    # Even legacy 'all_verified' campaigns must respect this sender's category.
    recipients = (await db.scalars(
        select(NewsletterSubscriber).where(
            NewsletterSubscriber.is_verified.is_(True),
            NewsletterSubscriber.consent_given.is_(True),
            NewsletterSubscriber.unsubscribed_at.is_(None),
            (NewsletterSubscriber.subscribed_pit_shop if pit_shop else
             NewsletterSubscriber.subscribed_community_events).is_(True),
        )
    )).all()
    if not recipients:
        raise ValueError("No verified subscribers have opted into this category.")
    result = await db.execute(
        update(EmailCampaign).where(
            EmailCampaign.id == campaign.id,
            EmailCampaign.status.in_(("approved", "scheduled")),
            EmailCampaign.approved_by_user_id.is_not(None),
        ).values(status="sending", total_recipients=len(recipients))
    )
    if result.rowcount != 1:
        raise ValueError("Campaign has already been queued or is missing owner approval.")
    job = NotificationJob(
        idempotency_key="campaign:" + campaign.id, audience=sender, campaign_id=campaign.id,
        created_by=campaign.approved_by_user_id, title=campaign.subject,
    )
    db.add(job)
    await db.flush()
    for sub in recipients:
        db.add(NotificationDelivery(
            job_id=job.id, recipient_key=sub.id, subscriber_id=sub.id, channel="email",
        ))
        db.add(EmailDeliveryLog(
            campaign_id=campaign.id, subscriber_id=sub.id, recipient_email=sub.email,
            sender_key=sender, status="queued",
        ))
