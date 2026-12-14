"""Link a double-opted-in newsletter address to the signed-in driver without changing login."""

from datetime import timedelta
import hmac
import secrets

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access_policy import get_access_context, AccessContext, provider_time_utc, evaluate_access_context
from app.core.config import get_settings
from app.core.database import get_db
from app.models.base import utc_now
from app.models.content import NewsletterSubscriber
from app.models.drivers import DriverProfile
from app.models.email_system import EmailSenderConfig
from app.models.notifications import DriverEmailChallenge
from app.models.users import AdminAuditLog
from app.services import email_service

router = APIRouter(prefix="/driver/delivery", tags=["Driver email preferences"])


def profile(ctx: AccessContext = Depends(get_access_context)) -> DriverProfile:
    if not ctx.driver or not ctx.user or not ctx.user.is_active:
        raise HTTPException(401, "Sign in to your driver profile first.")
    return ctx.driver


def digest(driver_id: str, code: str) -> str:
    return hmac.digest(get_settings().jwt_secret_key.encode(), f"driver-email:{driver_id}:{code}".encode(), "sha256").hex()


async def linked(db: AsyncSession, driver: DriverProfile):
    return await db.scalar(select(NewsletterSubscriber).where(NewsletterSubscriber.linked_driver_id == driver.id))


def preferences(sub: NewsletterSubscriber | None):
    return {
        "email": sub.email if sub else None,
        "community": bool(sub and sub.is_verified and sub.consent_given and not sub.unsubscribed_at and sub.subscribed_community_events),
        "pit_shop": bool(sub and sub.is_verified and sub.consent_given and not sub.unsubscribed_at and sub.subscribed_pit_shop),
    }


@router.get("")
async def read_prefs(driver: DriverProfile = Depends(profile), ctx: AccessContext = Depends(get_access_context),
                     db: AsyncSession = Depends(get_db)):
    return {
        **preferences(await linked(db, driver)), "discord": driver.discord_notify_enabled,
        "verified": evaluate_access_context(ctx.user, driver, allow_staff_preview=False).state == "verified_member",
    }


class Address(BaseModel):
    email: EmailStr = Field(max_length=255)


@router.post("/challenge")
async def send_code(
    payload: Address, driver: DriverProfile = Depends(profile), db: AsyncSession = Depends(get_db)
):
    address = payload.email.lower()
    sender = await db.scalar(select(EmailSenderConfig).where(
        EmailSenderConfig.sender_key == "community_events", EmailSenderConfig.is_active.is_(True),
        EmailSenderConfig.is_verified.is_(True),
    ))
    if not sender:
        raise HTTPException(503, "ASRT email verification is not configured yet.")
    await db.scalar(select(DriverProfile.id).where(DriverProfile.id == driver.id).with_for_update())
    if await linked(db, driver):
        raise HTTPException(409, "Disconnect your current email first.")
    now = utc_now()
    pending = await db.get(DriverEmailChallenge, driver.id)
    if pending and provider_time_utc(pending.updated_at) > now - timedelta(seconds=60):
        raise HTTPException(429, "Wait one minute before requesting another code.")
    if not pending:
        pending = DriverEmailChallenge(driver_id=driver.id)
        db.add(pending)
    code = f"{secrets.randbelow(100_000_000):08d}"
    pending.code_hash = digest(driver.id, code)
    pending.email = address
    pending.attempts = 0
    pending.expires_at = now + timedelta(minutes=10)
    await db.commit()
    ok, _ = await email_service.send_via_sender_config(
        sender, to_email=address, subject="ASRT driver email verification",
        body_text=(
            f"Enter {code} in your ASRT driver portal within ten minutes to link this email. "
            "Do not share this code. If you did not request it, ignore this email."
        ),
    )
    if not ok:
        raise HTTPException(503, "The email relay did not accept your code. Please try again later.")
    return {"status": "verification_pending"}


class Preferences(BaseModel):
    community: bool
    pit_shop: bool
    code: str | None = Field(default=None, pattern=r"^[0-9]{8}$")


@router.put("")
async def set_prefs(
    payload: Preferences, driver: DriverProfile = Depends(profile), db: AsyncSession = Depends(get_db)
):
    await db.scalar(select(DriverProfile.id).where(DriverProfile.id == driver.id).with_for_update())
    sub = await linked(db, driver)
    now = utc_now()
    if not sub:
        pending = await db.get(DriverEmailChallenge, driver.id, with_for_update=True)
        if (not pending or not payload.code or provider_time_utc(pending.expires_at) <= now
                or pending.attempts >= 5):
            raise HTTPException(400, "Request a new verification code.")
        if not hmac.compare_digest(digest(driver.id, payload.code), pending.code_hash):
            pending.attempts += 1
            await db.commit()
            raise HTTPException(400, "Incorrect code. Check your email.")
        sub = await db.scalar(select(NewsletterSubscriber).where(
            NewsletterSubscriber.email == pending.email,
        ).with_for_update())
        if sub and sub.linked_driver_id:
            raise HTTPException(409, "This email is linked to another driver.")
        if not sub:
            sub = NewsletterSubscriber(email=pending.email, source_path="/drivers/portal")
            db.add(sub)
        sub.is_verified = True
        sub.verified_at = now
        sub.linked_driver_id = driver.id
        sub.verification_token = None
        sub.unsubscribe_token = secrets.token_urlsafe(32)
        await db.delete(pending)
    sub.consent_given = payload.community or payload.pit_shop
    sub.consent_timestamp = now
    sub.subscribed_community_events = payload.community
    sub.subscribed_pit_shop = payload.pit_shop
    sub.unsubscribed_at = None if sub.consent_given else now
    db.add(AdminAuditLog(
        actor_user_id=driver.user_id, action="driver.email.preferences",
        resource_type="newsletter_subscriber", resource_id=driver.id,
        metadata_json={"community": payload.community, "pit_shop": payload.pit_shop},
    ))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "This email is already in use.")
    return preferences(sub)


@router.delete("")
async def unlink(driver: DriverProfile = Depends(profile), db: AsyncSession = Depends(get_db)):
    sub = await linked(db, driver)
    if sub:
        sub.linked_driver_id = None
        sub.unsubscribed_at = utc_now()
        sub.consent_timestamp = sub.unsubscribed_at
        sub.subscribed_community_events = sub.subscribed_pit_shop = sub.consent_given = False
        sub.verification_token = None
        sub.unsubscribe_token = secrets.token_urlsafe(32)
        db.add(AdminAuditLog(
            actor_user_id=driver.user_id, action="driver.email.unlink",
            resource_type="newsletter_subscriber", resource_id=driver.id,
        ))
        await db.commit()
    return preferences(None)
