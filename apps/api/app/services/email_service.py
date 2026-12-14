"""
Dual-Sender Email Delivery Service (Zero Paid Dependencies Required).

Supports two genuinely separate sender identities:
1. pit_shop         -> ASRT.co Pit Shop (India marketplace notices)
2. community_events -> ASRT / Discord & Events (worldwide community & racing notices)

Honesty & Safety Rules:
- Never claims email delivery succeeded unless a real SMTP handoff succeeded.
- Routine background product syncs NEVER trigger subscriber emails.
- Only owner-approved EmailCampaign records are dispatched.
- Free/self-hosted SMTP options (e.g. Postfix/Haraka on Oracle VPS, Zoho Mail Free SMTP,
  Brevo Free tier 300/day, or Gmail App Password for low-volume testing) work via standard SMTP
  with SPF/DKIM/DMARC deliverability guidance.
"""

import asyncio
from datetime import datetime, timezone
from email.message import EmailMessage
import logging
import smtplib
import ssl

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import decrypt_secret
from app.models.email_system import EmailCampaign, EmailSenderConfig
from app.services.notifications import queue_campaign

logger = logging.getLogger("asrt.email")


def _send_smtp_sync(
    *,
    host: str,
    port: int,
    username: str,
    password: str,
    use_tls: bool,
    from_header: str,
    reply_to: str,
    to_email: str,
    subject: str,
    body_text: str,
    body_html: str,
) -> tuple[bool, str]:
    msg = EmailMessage()
    msg["From"] = from_header
    msg["To"] = to_email
    if reply_to:
        msg["Reply-To"] = reply_to
    msg["Subject"] = subject
    msg.set_content(body_text or "ASRT Platform Notification")
    if body_html:
        msg.add_alternative(body_html, subtype="html")

    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=12, context=ssl.create_default_context()) as server:
                if username and password:
                    server.login(username, password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=12) as server:
                server.ehlo()
                if use_tls:
                    server.starttls(context=ssl.create_default_context())
                    server.ehlo()
                if username and password:
                    server.login(username, password)
                server.send_message(msg)
        return True, ""
    except Exception as exc:
        logger.warning("SMTP send failed (%s)", type(exc).__name__)
        return False, f"SMTP handoff failed ({type(exc).__name__})."


async def send_via_sender_config(
    sender: EmailSenderConfig,
    *,
    to_email: str,
    subject: str,
    body_text: str,
    body_html: str = "",
) -> tuple[bool, str]:
    if sender.provider_type == "unconfigured" or not sender.smtp_host or not sender.from_email:
        return (
            False,
            f"Sender '{sender.display_name}' is not configured with an SMTP host and sender address yet.",
        )

    if sender.smtp_port != 465 and not sender.use_tls and (sender.smtp_username or sender.encrypted_smtp_password):
        return False, "Authenticated SMTP requires TLS."
    password = ""
    if sender.encrypted_smtp_password:
        try:
            password = decrypt_secret(sender.encrypted_smtp_password)
        except Exception:
            return False, "Stored SMTP password could not be decrypted. Please re-enter credentials."

    from_header = f"{sender.display_name} <{sender.from_email}>"
    return await asyncio.to_thread(
        _send_smtp_sync,
        host=sender.smtp_host,
        port=sender.smtp_port,
        username=sender.smtp_username,
        password=password,
        use_tls=sender.use_tls,
        from_header=from_header,
        reply_to=sender.reply_to_email or sender.from_email,
        to_email=to_email,
        subject=subject,
        body_text=body_text,
        body_html=body_html,
    )


async def run_sender_test_delivery(
    db: AsyncSession,
    sender: EmailSenderConfig,
    to_email: str,
) -> tuple[bool, str]:
    now = datetime.now(timezone.utc)
    brand_title = (
        "ASRT.co PIT SHOP" if sender.sender_key == "pit_shop" else "ASRT / Discord & Events"
    )
    ok, err = await send_via_sender_config(
        sender,
        to_email=to_email,
        subject=f"[{brand_title}] SMTP Verification Test",
        body_text=(
            f"This is a genuine SMTP verification test from {brand_title} "
            f"({sender.from_email}). Your sender configuration is operational."
        ),
        body_html=(
            f"<div style='font-family:sans-serif;background:#090b0f;color:#fff;padding:24px'>"
            f"<h2 style='margin:0 0 8px'>{brand_title}</h2>"
            f"<p style='color:#b8c0cc'>Genuine SMTP verification test succeeded from "
            f"<strong>{sender.from_email}</strong>.</p></div>"
        ),
    )
    sender.last_tested_at = now
    sender.last_test_status = "success" if ok else "error"
    sender.last_test_error = "" if ok else err
    if ok:
        sender.is_verified = True
        sender.verified_at = now
    else:
        sender.is_active = sender.is_verified = False
        sender.verified_at = None
    await db.commit()
    return ok, err


async def dispatch_approved_campaign(db: AsyncSession, campaign: EmailCampaign) -> EmailCampaign:
    """
    Dispatches an owner-approved email campaign strictly using its designated sender identity
    to verified, non-unsubscribed subscribers matching the campaign's audience category.
    """
    if campaign.status not in ("approved", "scheduled"):
        raise ValueError(
            f"Campaign must be owner-approved before sending (current status: '{campaign.status}')."
        )

    if campaign.status == "scheduled":
        from app.models.racing import racing_time_utc

        if not campaign.scheduled_for or racing_time_utc(campaign.scheduled_for) > datetime.now(timezone.utc):
            raise ValueError("This scheduled campaign is not due yet.")

    sender = (
        await db.execute(
            select(EmailSenderConfig).where(EmailSenderConfig.sender_key == campaign.sender_key)
        )
    ).scalar_one_or_none()
    if sender is None or not sender.is_active or not sender.is_verified:
        raise ValueError(
            f"Sender identity '{campaign.sender_key}' must be verified (via real SMTP test) and active before dispatching campaigns."
        )

    await queue_campaign(db, campaign)
    await db.commit()
    await db.refresh(campaign)
    return campaign


async def run_due_email_campaigns_pass(db: AsyncSession) -> int:
    """Background worker pass: dispatches scheduled owner-approved campaigns whose time has arrived."""
    now = datetime.now(timezone.utc)
    due = (
        await db.execute(
            select(EmailCampaign.id).where(
                EmailCampaign.status == "scheduled",
                EmailCampaign.approved_by_user_id.is_not(None),
                EmailCampaign.scheduled_for.is_not(None),
                EmailCampaign.scheduled_for <= now,
            )
        )
    ).scalars().all()
    dispatched = 0
    for campaign_id in due:
        try:
            camp = await db.get(EmailCampaign, campaign_id)
            if not camp:
                continue
            await dispatch_approved_campaign(db, camp)
            dispatched += 1
        except Exception as exc:
            await db.rollback()
            logger.warning("Scheduled email campaign %s skipped/failed (%s)", campaign_id, type(exc).__name__)
    return dispatched
