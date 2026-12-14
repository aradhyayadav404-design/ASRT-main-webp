"""
Dual-Sender Email Subscriptions, Double Opt-In Verification, Preferences, Unsubscribe,
Sender Identity Configuration, and Approval-Gated Campaigns API.

Note: Email is NEVER used for website registration or login (Steam is the only website auth).
"""

from datetime import datetime, timedelta, timezone
from html import escape
import secrets

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.crypto import encrypt_secret
from app.core.database import get_db
from app.core.security import require_roles
from app.models.content import NewsletterSubscriber
from app.models.email_system import EmailCampaign, EmailDeliveryLog, EmailSenderConfig
from app.models.racing import racing_time_utc
from app.models.users import AdminAuditLog, User
from app.services.email_service import (
    dispatch_approved_campaign,
    run_sender_test_delivery,
    send_via_sender_config,
)

router = APIRouter(tags=["Dual-Sender Email System"])


def _audit(
    db: AsyncSession,
    *,
    actor: User,
    action: str,
    resource_type: str,
    resource_id: str | None,
    request: Request,
    metadata: dict | None = None,
) -> None:
    db.add(
        AdminAuditLog(
            actor_user_id=actor.id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            metadata_json=metadata or {},
            ip_address=request.client.host if request.client else None,
        )
    )


# ---------------------------------------------------------------------------
# Public Subscription, Verification, Preferences & Unsubscribe (Not Auth!)
# ---------------------------------------------------------------------------
class DualEmailSubscribeRequest(BaseModel):
    email: EmailStr = Field(max_length=255)
    explicit_consent: bool
    subscribed_pit_shop: bool = False
    subscribed_community_events: bool = True
    source_path: str = Field(default="/", max_length=200)


class EmailVerifyRequest(BaseModel):
    token: str = Field(min_length=12, max_length=200)


class EmailPreferencesUpdateRequest(BaseModel):
    subscribed_pit_shop: bool
    subscribed_community_events: bool


@router.post("/public/email/subscribe", status_code=status.HTTP_201_CREATED)
async def subscribe_email_updates(
    payload: DualEmailSubscribeRequest,
    db: AsyncSession = Depends(get_db),
):
    if not payload.explicit_consent:
        raise HTTPException(
            status_code=400,
            detail="Explicit opt-in consent is required to subscribe to email updates.",
        )
    if not payload.subscribed_pit_shop and not payload.subscribed_community_events:
        raise HTTPException(
            status_code=400,
            detail="Please select at least one category (ASRT.co Pit Shop or ASRT / Discord & Events).",
        )

    email_norm = payload.email.lower().strip()
    now = datetime.now(timezone.utc)
    settings = get_settings()
    preview = not settings.is_production and (settings.asrt_env == "test" or settings.enable_local_dev_auth_helpers)
    preferred_key = "pit_shop" if payload.subscribed_pit_shop and not payload.subscribed_community_events else "community_events"
    sender = await db.scalar(select(EmailSenderConfig).where(
        EmailSenderConfig.sender_key == preferred_key,
        EmailSenderConfig.is_active.is_(True), EmailSenderConfig.is_verified.is_(True),
    ))
    if sender is None and not preview:
        raise HTTPException(503, "Email confirmation is unavailable. Please try again later.")
    response = {
        "status": "verification_pending",
        "message": "For a new subscription, check your inbox for a confirmation link valid for 24 hours. Manage an existing subscription in the portal or via a link in an ASRT email.",
    }

    existing = (
        await db.execute(
            select(NewsletterSubscriber).where(NewsletterSubscriber.email == email_norm).with_for_update()
        )
    ).scalar_one_or_none()

    if existing is not None:
        if existing.linked_driver_id or existing.is_verified and existing.unsubscribed_at is None:
            return response
        if existing.verification_token and existing.consent_timestamp:
            last_request = existing.consent_timestamp
            if last_request.tzinfo is None:
                last_request = last_request.replace(tzinfo=timezone.utc)
            if now - last_request < timedelta(minutes=1):
                return response

        # Keep opted-out addresses inactive until a new link is confirmed.
        existing.consent_given = True
        existing.consent_timestamp = now
        existing.is_verified = False
        existing.subscribed_pit_shop = payload.subscribed_pit_shop
        existing.subscribed_community_events = payload.subscribed_community_events
        existing.verification_token = secrets.token_urlsafe(32)
        sub = existing
    else:
        sub = NewsletterSubscriber(
            email=email_norm,
            consent_given=True,
            consent_timestamp=now,
            is_verified=False,
            verification_token=secrets.token_urlsafe(32),
            subscribed_pit_shop=payload.subscribed_pit_shop,
            subscribed_community_events=payload.subscribed_community_events,
            source_path=payload.source_path[:200],
            unsubscribe_token=secrets.token_urlsafe(32),
        )
        db.add(sub)

    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        if await db.scalar(select(NewsletterSubscriber.id).where(NewsletterSubscriber.email == email_norm)):
            return response
        raise

    # Attempt real verification email using appropriate verified active sender
    verify_url = f"{settings.frontend_url.rstrip('/')}/email/verify?token={sub.verification_token}"
    if sender is not None:
        accepted, _ = await send_via_sender_config(
            sender,
            to_email=sub.email,
            subject=f"[{sender.display_name}] Confirm Your Email Subscription",
            body_text=f"Confirm your ASRT email subscription within 24 hours\n{verify_url}",
            body_html=f"<p>Confirm your subscription to <strong>{escape(sender.display_name)}</strong> within 24 hours. <a href='{escape(verify_url)}'>Confirm email</a></p>",
        )
        if not accepted and not preview:
            await db.execute(update(NewsletterSubscriber).where(
                NewsletterSubscriber.id == sub.id, NewsletterSubscriber.verification_token == sub.verification_token
            ).values(verification_token=None))
            await db.commit()
            raise HTTPException(503, "The email relay was unavailable. Please try again later.")
    if preview:
        response.update(
            dev_verification_url=verify_url,
            dev_verification_token=sub.verification_token,
            dev_unsubscribe_token=sub.unsubscribe_token,
        )
    return response


@router.post("/public/email/verify")
async def verify_email_subscription(
    payload: EmailVerifyRequest,
    db: AsyncSession = Depends(get_db),
):
    sub = (
        await db.execute(
            select(NewsletterSubscriber).where(
                NewsletterSubscriber.verification_token == payload.token.strip(),
                NewsletterSubscriber.is_verified.is_(False),
                NewsletterSubscriber.consent_timestamp > datetime.now(timezone.utc) - timedelta(hours=24),
            ).with_for_update()
        )
    ).scalar_one_or_none()
    if sub is None:
        raise HTTPException(status_code=404, detail="Invalid or expired verification token.")

    sub.is_verified = True
    sub.verified_at = datetime.now(timezone.utc)
    sub.verification_token = None
    sub.unsubscribed_at = None
    await db.commit()
    return {
        "status": "verified",
        "email": sub.email,
        "subscribed_pit_shop": sub.subscribed_pit_shop,
        "subscribed_community_events": sub.subscribed_community_events,
        "unsubscribe_token": sub.unsubscribe_token,
        "message": "Your email subscription is now verified.",
    }


@router.get("/public/email/preferences/{unsubscribe_token}")
async def get_email_preferences(
    unsubscribe_token: str,
    db: AsyncSession = Depends(get_db),
):
    sub = (
        await db.execute(
            select(NewsletterSubscriber).where(
                NewsletterSubscriber.unsubscribe_token == unsubscribe_token
            )
        )
    ).scalar_one_or_none()
    if sub is None:
        raise HTTPException(status_code=404, detail="Subscription record not found.")
    return {
        "email": sub.email,
        "is_verified": sub.is_verified,
        "is_unsubscribed": sub.unsubscribed_at is not None,
        "subscribed_pit_shop": sub.subscribed_pit_shop,
        "subscribed_community_events": sub.subscribed_community_events,
    }


@router.patch("/public/email/preferences/{unsubscribe_token}")
async def update_email_preferences(
    unsubscribe_token: str,
    payload: EmailPreferencesUpdateRequest,
    db: AsyncSession = Depends(get_db),
):
    sub = (
        await db.execute(
            select(NewsletterSubscriber).where(
                NewsletterSubscriber.unsubscribe_token == unsubscribe_token
            ).with_for_update()
        )
    ).scalar_one_or_none()
    if sub is None:
        raise HTTPException(status_code=404, detail="Subscription record not found.")
    if not sub.is_verified and (payload.subscribed_pit_shop or payload.subscribed_community_events):
        raise HTTPException(status_code=409, detail="Confirm your email before enabling subscription categories.")
    sub.subscribed_pit_shop = payload.subscribed_pit_shop
    sub.subscribed_community_events = payload.subscribed_community_events
    sub.consent_given = payload.subscribed_pit_shop or payload.subscribed_community_events
    sub.consent_timestamp = datetime.now(timezone.utc)
    if payload.subscribed_pit_shop or payload.subscribed_community_events:
        sub.unsubscribed_at = None
    else:
        sub.unsubscribed_at = datetime.now(timezone.utc)
        sub.verification_token = None
    await db.commit()
    return {
        "status": "updated",
        "subscribed_pit_shop": sub.subscribed_pit_shop,
        "subscribed_community_events": sub.subscribed_community_events,
        "is_unsubscribed": sub.unsubscribed_at is not None,
    }


@router.post("/public/email/unsubscribe/{unsubscribe_token}")
async def unsubscribe_email_updates(
    unsubscribe_token: str,
    db: AsyncSession = Depends(get_db),
):
    sub = (
        await db.execute(
            select(NewsletterSubscriber).where(
                NewsletterSubscriber.unsubscribe_token == unsubscribe_token
            ).with_for_update()
        )
    ).scalar_one_or_none()
    if sub is None:
        raise HTTPException(status_code=404, detail="Unsubscribe link not found.")
    sub.unsubscribed_at = datetime.now(timezone.utc)
    sub.consent_given = False
    sub.consent_timestamp = sub.unsubscribed_at
    sub.verification_token = None
    sub.subscribed_pit_shop = False
    sub.subscribed_community_events = False
    await db.commit()
    return {
        "status": "unsubscribed",
        "email": sub.email,
        "message": "You have been unsubscribed from all ASRT email lists.",
    }


# ---------------------------------------------------------------------------
# Owner Admin Dual-Sender Configuration, Subscribers & Approval-Gated Campaigns
# ---------------------------------------------------------------------------
class SenderConfigUpdateRequest(BaseModel):
    display_name: str = Field(min_length=2, max_length=140)
    from_email: str = Field(default="", max_length=255)
    reply_to_email: str = Field(default="", max_length=255)
    provider_type: str = Field(default="smtp", pattern=r"^(unconfigured|smtp|self_hosted_relay)$")
    smtp_host: str = Field(default="", max_length=255)
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str = Field(default="", max_length=255)
    smtp_password: str | None = Field(default=None, max_length=512)
    clear_password: bool = False
    use_tls: bool = True
    is_active: bool = False


class SenderTestRequest(BaseModel):
    to_email: EmailStr


class CampaignCreateRequest(BaseModel):
    sender_key: str = Field(pattern=r"^(pit_shop|community_events)$")
    subject: str = Field(min_length=3, max_length=220)
    preview_text: str = Field(default="", max_length=260)
    body_html: str = Field(default="", max_length=100_000)
    body_text: str = Field(min_length=5, max_length=50_000)
    cadence_type: str = Field(default="instant_approved", pattern=r"^(instant_approved|digest|monthly)$")
    audience_filter: str = Field(
        default="community_verified",
        pattern=r"^(pit_shop_verified|community_verified|all_verified)$",
    )
    scheduled_for: datetime | None = None


def _serialize_sender(s: EmailSenderConfig) -> dict:
    return {
        "id": s.id,
        "sender_key": s.sender_key,
        "display_name": s.display_name,
        "from_email": s.from_email,
        "reply_to_email": s.reply_to_email,
        "provider_type": s.provider_type,
        "smtp_host": s.smtp_host,
        "smtp_port": s.smtp_port,
        "smtp_username": s.smtp_username,
        "has_smtp_password": bool(s.encrypted_smtp_password),
        "use_tls": s.use_tls,
        "is_verified": s.is_verified,
        "verified_at": s.verified_at.isoformat() if s.verified_at else None,
        "is_active": s.is_active,
        "last_test_status": s.last_test_status,
        "last_test_error": s.last_test_error,
        "last_tested_at": s.last_tested_at.isoformat() if s.last_tested_at else None,
    }


@router.get("/admin/email/senders")
async def admin_list_email_senders(
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(require_roles("owner")),
):
    rows = (
        await db.execute(select(EmailSenderConfig).order_by(EmailSenderConfig.sender_key.asc()))
    ).scalars().all()
    return {
        "deliverability_note": (
            "Configure separate senders for community updates and Pit Shop promotions. Use an approved SMTP "
            "relay and configure SPF, DKIM and DMARC for the sending domain. Save the sender, run a test, "
            "then enable Active and save again. The relay accepting a test does not guarantee inbox placement."
        ),
        "senders": [_serialize_sender(s) for s in rows],
    }


@router.put("/admin/email/senders/{sender_key}")
async def admin_update_email_sender(
    sender_key: str,
    payload: SenderConfigUpdateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner")),
):
    if sender_key not in ("pit_shop", "community_events"):
        raise HTTPException(status_code=400, detail="sender_key must be 'pit_shop' or 'community_events'.")
    if any("\n" in v or "\r" in v for v in (payload.display_name, payload.from_email, payload.reply_to_email)):
        raise HTTPException(422, "Use one line for each email header.")

    sender = (
        await db.execute(
            select(EmailSenderConfig).where(EmailSenderConfig.sender_key == sender_key)
        )
    ).scalar_one_or_none()
    if sender is None:
        sender = EmailSenderConfig(sender_key=sender_key, display_name=payload.display_name)
        db.add(sender)

    # Never forward an existing secret to a replacement relay.
    if sender.smtp_host != payload.smtp_host.strip() or sender.smtp_port != payload.smtp_port:
        sender.encrypted_smtp_password = ""
    if (sender.smtp_host != payload.smtp_host.strip() or sender.from_email != payload.from_email.strip()
            or sender.smtp_port != payload.smtp_port or sender.smtp_username != payload.smtp_username.strip()
            or sender.use_tls != payload.use_tls or sender.provider_type != payload.provider_type
            or payload.smtp_password or payload.clear_password):
        sender.is_verified = False
        sender.verified_at = None
        sender.last_test_status = "never"
        sender.last_test_error = ""

    sender.display_name = payload.display_name.strip()
    sender.from_email = payload.from_email.strip()
    sender.reply_to_email = payload.reply_to_email.strip()
    sender.provider_type = payload.provider_type
    sender.smtp_host = payload.smtp_host.strip()
    sender.smtp_port = payload.smtp_port
    sender.smtp_username = payload.smtp_username.strip()
    sender.use_tls = payload.use_tls
    # Only allow active=True if already verified or stay False until tested
    sender.is_active = bool(payload.is_active and sender.is_verified)

    if payload.clear_password:
        sender.encrypted_smtp_password = ""
    elif payload.smtp_password:
        sender.encrypted_smtp_password = encrypt_secret(payload.smtp_password)

    _audit(
        db,
        actor=current_user,
        action="admin.email.sender.update",
        resource_type="email_sender_config",
        resource_id=sender_key,
        request=request,
        metadata={"provider_type": sender.provider_type, "from_email": sender.from_email},
    )
    await db.commit()
    await db.refresh(sender)
    return _serialize_sender(sender)


@router.post("/admin/email/senders/{sender_key}/test")
async def admin_test_email_sender(
    sender_key: str,
    payload: SenderTestRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner")),
):
    sender = (
        await db.execute(
            select(EmailSenderConfig).where(EmailSenderConfig.sender_key == sender_key)
        )
    ).scalar_one_or_none()
    if sender is None:
        raise HTTPException(status_code=404, detail="Email sender configuration not found.")

    ok, err = await run_sender_test_delivery(db, sender, payload.to_email)
    _audit(
        db,
        actor=current_user,
        action="admin.email.sender.test",
        resource_type="email_sender_config",
        resource_id=sender_key,
        request=request,
        metadata={"to_email": payload.to_email, "success": ok},
    )
    await db.commit()
    return {
        "sender_key": sender_key,
        "success": ok,
        "error": err,
        "is_verified": sender.is_verified,
    }


@router.get("/admin/email/subscribers")
async def admin_list_email_subscribers(
    category: str | None = Query(default=None),
    verified_only: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(require_roles("owner")),
):
    query = select(NewsletterSubscriber).order_by(NewsletterSubscriber.created_at.desc())
    if verified_only:
        query = query.where(NewsletterSubscriber.is_verified.is_(True))
    if category == "pit_shop":
        query = query.where(NewsletterSubscriber.subscribed_pit_shop.is_(True))
    elif category == "community_events":
        query = query.where(NewsletterSubscriber.subscribed_community_events.is_(True))

    subscribers = query.order_by(None).subquery()
    active = (subscribers.c.is_verified.is_(True) & subscribers.c.consent_given.is_(True)
              & subscribers.c.unsubscribed_at.is_(None))
    counts = (await db.execute(select(
        func.count().label("total"),
        func.count().filter(active).label("verified_active"),
        func.count().filter(active, subscribers.c.subscribed_pit_shop.is_(True)).label("pit_shop_verified"),
        func.count().filter(active, subscribers.c.subscribed_community_events.is_(True)).label("community_verified"),
    ).select_from(subscribers))).mappings().one()
    rows = (await db.execute(query.limit(200))).scalars().all()
    return {
        "counts": dict(counts),
        "subscribers": [
            {
                "id": r.id,
                "email": r.email,
                "is_verified": r.is_verified,
                "verified_at": r.verified_at.isoformat() if r.verified_at else None,
                "subscribed_pit_shop": r.subscribed_pit_shop,
                "subscribed_community_events": r.subscribed_community_events,
                "is_unsubscribed": r.unsubscribed_at is not None,
                "source_path": r.source_path,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ],
    }


@router.get("/admin/email/campaigns")
async def admin_list_email_campaigns(
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(require_roles("owner")),
):
    rows = (
        await db.execute(select(EmailCampaign).order_by(EmailCampaign.created_at.desc()).limit(100))
    ).scalars().all()
    return [
        {
            "id": c.id,
            "sender_key": c.sender_key,
            "subject": c.subject,
            "preview_text": c.preview_text,
            "cadence_type": c.cadence_type,
            "audience_filter": c.audience_filter,
            "status": c.status,
            "approved_at": c.approved_at.isoformat() if c.approved_at else None,
            "scheduled_for": racing_time_utc(c.scheduled_for),
            "sent_at": c.sent_at.isoformat() if c.sent_at else None,
            "total_recipients": c.total_recipients,
            "sent_count": c.sent_count,
            "failed_count": c.failed_count,
            "created_at": c.created_at.isoformat(),
        }
        for c in rows
    ]


@router.post("/admin/email/campaigns", status_code=status.HTTP_201_CREATED)
async def admin_create_email_campaign(
    payload: CampaignCreateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner")),
):
    category = "pit_shop_verified" if payload.sender_key == "pit_shop" else "community_verified"
    if payload.audience_filter not in (category, "all_verified"):
        raise HTTPException(422, "Choose the subscriber category for this sender.")
    if "\n" in payload.subject or "\r" in payload.subject or len(payload.subject.strip()) < 3 or len(payload.body_text.strip()) < 5:
        raise HTTPException(422, "Provide a single-line subject and an email body.")
    if payload.scheduled_for and (payload.scheduled_for.utcoffset() is None
                                  or payload.scheduled_for <= datetime.now(timezone.utc)):
        raise HTTPException(422, "Choose a future time with a time zone.")
    camp = EmailCampaign(
        sender_key=payload.sender_key,
        subject=payload.subject.strip(),
        preview_text=payload.preview_text.strip(),
        body_html=payload.body_html,
        body_text=payload.body_text.strip(),
        cadence_type=payload.cadence_type,
        audience_filter=category,
        status="draft",
        scheduled_for=racing_time_utc(payload.scheduled_for),
        created_by_user_id=current_user.id,
    )
    db.add(camp)
    await db.flush()
    _audit(
        db,
        actor=current_user,
        action="admin.email.campaign.create",
        resource_type="email_campaign",
        resource_id=camp.id,
        request=request,
        metadata={"sender_key": camp.sender_key, "subject": camp.subject},
    )
    await db.commit()
    return {"id": camp.id, "status": camp.status}


@router.get("/admin/email/campaigns/{campaign_id}")
async def admin_preview_campaign(
    campaign_id: str, db: AsyncSession = Depends(get_db), _: User = Depends(require_roles("owner")),
):
    camp = await db.get(EmailCampaign, campaign_id)
    if not camp:
        raise HTTPException(404, "Campaign not found.")
    return {"body_text": camp.body_text, "body_html": camp.body_html}


@router.post("/admin/email/campaigns/{campaign_id}/cancel")
async def admin_cancel_campaign(
    campaign_id: str, request: Request,
    db: AsyncSession = Depends(get_db), owner: User = Depends(require_roles("owner")),
):
    result = await db.execute(update(EmailCampaign).where(
        EmailCampaign.id == campaign_id, EmailCampaign.status.in_(("draft", "approved", "scheduled")),
    ).values(status="cancelled"))
    if result.rowcount != 1:
        raise HTTPException(409, "This campaign is unavailable or has already entered the delivery queue.")
    _audit(db, actor=owner, action="admin.email.campaign.cancel", resource_type="email_campaign",
           resource_id=campaign_id, request=request)
    await db.commit()
    return {"status": "cancelled"}


@router.post("/admin/email/campaigns/{campaign_id}/approve")
async def admin_approve_email_campaign(
    campaign_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner")),
):
    camp = (
        await db.execute(select(EmailCampaign).where(EmailCampaign.id == campaign_id))
    ).scalar_one_or_none()
    if camp is None:
        raise HTTPException(status_code=404, detail="Campaign not found.")
    if camp.status not in ("draft", "approved"):
        raise HTTPException(status_code=400, detail=f"Cannot approve campaign in '{camp.status}' state.")

    next_status = "scheduled" if camp.scheduled_for else "approved"
    if camp.scheduled_for and racing_time_utc(camp.scheduled_for) <= datetime.now(timezone.utc):
        raise HTTPException(409, "The scheduled time has passed. Create a new campaign before approving.")
    result = await db.execute(update(EmailCampaign).where(
        EmailCampaign.id == campaign_id, EmailCampaign.status.in_(("draft", "approved")),
    ).values(approved_by_user_id=current_user.id, approved_at=datetime.now(timezone.utc), status=next_status))
    if result.rowcount != 1:
        raise HTTPException(409, "Campaign state changed. Refresh and try again.")
    _audit(
        db,
        actor=current_user,
        action="admin.email.campaign.approve",
        resource_type="email_campaign",
        resource_id=camp.id,
        request=request,
        metadata={"status": camp.status},
    )
    await db.commit()
    return {"id": camp.id, "status": camp.status}


@router.post("/admin/email/campaigns/{campaign_id}/send")
async def admin_send_email_campaign(
    campaign_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner")),
):
    camp = (
        await db.execute(select(EmailCampaign).where(EmailCampaign.id == campaign_id))
    ).scalar_one_or_none()
    if camp is None:
        raise HTTPException(status_code=404, detail="Campaign not found.")

    try:
        updated = await dispatch_approved_campaign(db, camp)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    _audit(
        db,
        actor=current_user,
        action="admin.email.campaign.send",
        resource_type="email_campaign",
        resource_id=camp.id,
        request=request,
        metadata={"sent_count": updated.sent_count, "failed_count": updated.failed_count},
    )
    await db.commit()
    return {
        "id": updated.id,
        "status": updated.status,
        "total_recipients": updated.total_recipients,
        "sent_count": updated.sent_count,
        "failed_count": updated.failed_count,
    }


@router.get("/admin/email/campaigns/{campaign_id}/logs")
async def admin_list_campaign_delivery_logs(
    campaign_id: str,
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(require_roles("owner")),
):
    rows = (
        await db.execute(
            select(EmailDeliveryLog)
            .where(EmailDeliveryLog.campaign_id == campaign_id)
            .order_by(EmailDeliveryLog.created_at.desc())
            .limit(200)
        )
    ).scalars().all()
    return [
        {
            "id": l.id,
            "recipient_email": l.recipient_email,
            "sender_key": l.sender_key,
            "status": l.status,
            "error_message": l.error_message,
            "attempt_count": l.attempt_count,
            "sent_at": l.sent_at.isoformat() if l.sent_at else None,
        }
        for l in rows
    ]
