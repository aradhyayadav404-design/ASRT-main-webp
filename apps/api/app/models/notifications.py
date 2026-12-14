"""Durable notification outbox. Destinations are resolved at dispatch, never copied into payloads."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, utc_now


class WorkerHeartbeat(Base):
    """One row per scheduled task. Stored in the central DB for separate worker processes."""

    __tablename__ = "worker_heartbeats"

    task: Mapped[str] = mapped_column(String(64), primary_key=True)
    status: Mapped[str] = mapped_column(String(16))
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    interval_seconds: Mapped[int] = mapped_column(Integer)
    processed: Mapped[int] = mapped_column(Integer)


class NotificationJob(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "notification_jobs"

    idempotency_key: Mapped[str] = mapped_column(String(180), unique=True)
    request_hash: Mapped[str] = mapped_column(String(64), default="")
    title: Mapped[str] = mapped_column(String(220))
    message: Mapped[str] = mapped_column(Text, default="")
    audience: Mapped[str] = mapped_column(String(32))
    event_id: Mapped[str | None] = mapped_column(ForeignKey("racing_events.id", ondelete="CASCADE"))
    campaign_id: Mapped[str | None] = mapped_column(ForeignKey("email_campaigns.id", ondelete="CASCADE"))
    channel_id: Mapped[str | None] = mapped_column(String(24))
    guild_id: Mapped[str | None] = mapped_column(String(24))
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class NotificationDelivery(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "notification_deliveries"
    __table_args__ = (
        UniqueConstraint("job_id", "recipient_key", "channel", name="uq_delivery_recipient"),
        Index("ix_delivery_work", "channel", "status", "due_at"),
    )

    job_id: Mapped[str] = mapped_column(ForeignKey("notification_jobs.id", ondelete="CASCADE"))
    recipient_key: Mapped[str] = mapped_column(String(36))
    driver_id: Mapped[str | None] = mapped_column(ForeignKey("driver_profiles.id", ondelete="CASCADE"))
    subscriber_id: Mapped[str | None] = mapped_column(ForeignKey("newsletter_subscribers.id", ondelete="SET NULL"))
    channel: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    lease: Mapped[str | None] = mapped_column(String(36))
    reason: Mapped[str] = mapped_column(String(100), default="")


class DriverEmailChallenge(Base, TimestampMixin):
    __tablename__ = "driver_email_challenges"

    driver_id: Mapped[str] = mapped_column(ForeignKey("driver_profiles.id", ondelete="CASCADE"), primary_key=True)
    email: Mapped[str] = mapped_column(String(255))
    code_hash: Mapped[str] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
