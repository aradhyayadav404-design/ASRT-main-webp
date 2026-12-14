"""Persistent racing and community notifications, delivery leases and email verification."""

from alembic import op
import sqlalchemy as sa

revision = "a1ea541dc901"
down_revision = "93b6c42af2d1"
branch_labels = None
depends_on = None


def timestamps():
    return (
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def upgrade():
    op.create_table(
        "notification_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("idempotency_key", sa.String(180), unique=True, nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("title", sa.String(220), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("audience", sa.String(32), nullable=False),
        sa.Column("event_id", sa.String(36), sa.ForeignKey("racing_events.id", ondelete="CASCADE")),
        sa.Column("campaign_id", sa.String(36), sa.ForeignKey("email_campaigns.id", ondelete="CASCADE")),
        sa.Column("channel_id", sa.String(24)),
        sa.Column("guild_id", sa.String(24)),
        sa.Column("starts_at", sa.DateTime(timezone=True)),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        *timestamps(),
    )
    op.create_table(
        "notification_deliveries",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("job_id", sa.String(36), sa.ForeignKey("notification_jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("recipient_key", sa.String(36), nullable=False),
        sa.Column("driver_id", sa.String(36), sa.ForeignKey("driver_profiles.id", ondelete="CASCADE")),
        sa.Column("subscriber_id", sa.String(36), sa.ForeignKey("newsletter_subscribers.id", ondelete="SET NULL")),
        sa.Column("channel", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease", sa.String(36)),
        sa.Column("reason", sa.String(100), nullable=False),
        sa.UniqueConstraint("job_id", "recipient_key", "channel", name="uq_delivery_recipient"),
        *timestamps(),
    )
    op.create_index("ix_delivery_work", "notification_deliveries", ["channel", "status", "due_at"])
    op.create_table(
        "driver_email_challenges",
        sa.Column("driver_id", sa.String(36), sa.ForeignKey("driver_profiles.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("code_hash", sa.String(64), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        *timestamps(),
    )
    op.create_index("ix_newsletter_subscribers_linked_driver_id", "newsletter_subscribers", ["linked_driver_id"])


def downgrade():
    op.drop_index("ix_newsletter_subscribers_linked_driver_id", table_name="newsletter_subscribers")
    op.drop_table("driver_email_challenges")
    op.drop_table("notification_deliveries")
    op.drop_table("notification_jobs")
