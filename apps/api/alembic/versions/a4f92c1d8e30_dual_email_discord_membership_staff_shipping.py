"""dual_email_discord_membership_staff_shipping

Revision ID: a4f92c1d8e30
Revises: 51d33c2e83d5
Create Date: 2026-12-09 04:15:00.000000

Adds:
- EmailSenderConfig, EmailCampaign, EmailDeliveryLog (3 new tables -> 45 total)
- NewsletterSubscriber verification, category preferences & driver link columns
- DriverProfile discord_server_member_verified & discord_server_verified_at
- RetailerOffer shipping_info
- User permissions_json & invited_by_user_id
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a4f92c1d8e30"
down_revision: Union[str, None] = "51d33c2e83d5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Dual-Sender Email System Tables
    op.create_table(
        "email_sender_configs",
        sa.Column("sender_key", sa.String(length=48), nullable=False),
        sa.Column("display_name", sa.String(length=140), nullable=False),
        sa.Column("from_email", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("reply_to_email", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("provider_type", sa.String(length=48), nullable=False, server_default="unconfigured"),
        sa.Column("smtp_host", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("smtp_port", sa.Integer(), nullable=False, server_default="587"),
        sa.Column("smtp_username", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("encrypted_smtp_password", sa.Text(), nullable=False, server_default=""),
        sa.Column("use_tls", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("last_test_status", sa.String(length=32), nullable=False, server_default="never"),
        sa.Column("last_test_error", sa.Text(), nullable=False, server_default=""),
        sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sender_key", name="uq_email_sender_key"),
    )
    op.create_index("ix_email_sender_configs_sender_key", "email_sender_configs", ["sender_key"], unique=True)

    op.create_table(
        "email_campaigns",
        sa.Column("sender_key", sa.String(length=48), nullable=False),
        sa.Column("subject", sa.String(length=220), nullable=False),
        sa.Column("preview_text", sa.String(length=260), nullable=False, server_default=""),
        sa.Column("body_html", sa.Text(), nullable=False, server_default=""),
        sa.Column("body_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("cadence_type", sa.String(length=32), nullable=False, server_default="instant_approved"),
        sa.Column("audience_filter", sa.String(length=48), nullable=False, server_default="community_verified"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by_user_id", sa.String(length=36), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("total_recipients", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sent_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by_user_id", sa.String(length=36), nullable=True),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["approved_by_user_id"], ["users.id"], name="fk_email_campaigns_approved_by", ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], name="fk_email_campaigns_created_by", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_email_campaigns_sender_key", "email_campaigns", ["sender_key"], unique=False)
    op.create_index("ix_email_campaigns_status", "email_campaigns", ["status"], unique=False)

    op.create_table(
        "email_delivery_logs",
        sa.Column("campaign_id", sa.String(length=36), nullable=False),
        sa.Column("subscriber_id", sa.String(length=36), nullable=True),
        sa.Column("recipient_email", sa.String(length=255), nullable=False),
        sa.Column("sender_key", sa.String(length=48), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("error_message", sa.Text(), nullable=False, server_default=""),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["campaign_id"], ["email_campaigns.id"], name="fk_email_delivery_campaign", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["subscriber_id"], ["newsletter_subscribers.id"], name="fk_email_delivery_sub", ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_email_delivery_logs_campaign_id", "email_delivery_logs", ["campaign_id"], unique=False)
    op.create_index("ix_email_delivery_logs_recipient_email", "email_delivery_logs", ["recipient_email"], unique=False)
    op.create_index("ix_email_delivery_logs_status", "email_delivery_logs", ["status"], unique=False)

    # 2. Extend driver_profiles with Discord server-membership verification
    with op.batch_alter_table("driver_profiles") as batch_op:
        batch_op.add_column(
            sa.Column(
                "discord_server_member_verified",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(
            sa.Column("discord_server_verified_at", sa.DateTime(timezone=True), nullable=True)
        )

    # 3. Extend retailer_offers with shipping_info
    with op.batch_alter_table("retailer_offers") as batch_op:
        batch_op.add_column(
            sa.Column("shipping_info", sa.String(length=240), nullable=False, server_default="")
        )

    # 4. Extend users with granular staff permissions & inviter link
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(
            sa.Column("permissions_json", sa.JSON(), nullable=False, server_default="[]")
        )
        batch_op.add_column(sa.Column("invited_by_user_id", sa.String(length=36), nullable=True))
        batch_op.create_foreign_key(
            "fk_users_invited_by", "users", ["invited_by_user_id"], ["id"], ondelete="SET NULL"
        )

    # 5. Extend newsletter_subscribers for double opt-in verification & category preferences
    with op.batch_alter_table("newsletter_subscribers") as batch_op:
        batch_op.add_column(
            sa.Column("is_verified", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch_op.add_column(sa.Column("verification_token", sa.String(length=128), nullable=True))
        batch_op.add_column(sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(
            sa.Column("subscribed_pit_shop", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch_op.add_column(
            sa.Column(
                "subscribed_community_events",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            )
        )
        batch_op.add_column(
            sa.Column("source_path", sa.String(length=200), nullable=False, server_default="")
        )
        batch_op.add_column(sa.Column("linked_driver_id", sa.String(length=36), nullable=True))
        batch_op.create_unique_constraint("uq_newsletter_verification_token", ["verification_token"])
        batch_op.create_foreign_key(
            "fk_newsletter_linked_driver",
            "driver_profiles",
            ["linked_driver_id"],
            ["id"],
            ondelete="SET NULL",
        )
    op.create_index(
        "ix_newsletter_subscribers_is_verified",
        "newsletter_subscribers",
        ["is_verified"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_newsletter_subscribers_is_verified", table_name="newsletter_subscribers")
    with op.batch_alter_table("newsletter_subscribers") as batch_op:
        batch_op.drop_constraint("fk_newsletter_linked_driver", type_="foreignkey")
        batch_op.drop_constraint("uq_newsletter_verification_token", type_="unique")
        batch_op.drop_column("linked_driver_id")
        batch_op.drop_column("source_path")
        batch_op.drop_column("subscribed_community_events")
        batch_op.drop_column("subscribed_pit_shop")
        batch_op.drop_column("verified_at")
        batch_op.drop_column("verification_token")
        batch_op.drop_column("is_verified")

    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_constraint("fk_users_invited_by", type_="foreignkey")
        batch_op.drop_column("invited_by_user_id")
        batch_op.drop_column("permissions_json")

    with op.batch_alter_table("retailer_offers") as batch_op:
        batch_op.drop_column("shipping_info")

    with op.batch_alter_table("driver_profiles") as batch_op:
        batch_op.drop_column("discord_server_verified_at")
        batch_op.drop_column("discord_server_member_verified")

    op.drop_index("ix_email_delivery_logs_status", table_name="email_delivery_logs")
    op.drop_index("ix_email_delivery_logs_recipient_email", table_name="email_delivery_logs")
    op.drop_index("ix_email_delivery_logs_campaign_id", table_name="email_delivery_logs")
    op.drop_table("email_delivery_logs")

    op.drop_index("ix_email_campaigns_status", table_name="email_campaigns")
    op.drop_index("ix_email_campaigns_sender_key", table_name="email_campaigns")
    op.drop_table("email_campaigns")

    op.drop_index("ix_email_sender_configs_sender_key", table_name="email_sender_configs")
    op.drop_table("email_sender_configs")
