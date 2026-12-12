"""Add a per-race registration eligibility rule.

Revision ID: 93b6c42af2d1
Revises: d4a8e2f7c901
"""

from alembic import op
import sqlalchemy as sa


revision = "93b6c42af2d1"
down_revision = "d4a8e2f7c901"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "racing_events",
        sa.Column(
            "eligibility",
            sa.String(32),
            sa.CheckConstraint(
                "eligibility IN ('driver', 'verified_member', 'sim_shepherd')",
                name="ck_racing_events_eligibility",
            ),
            server_default="driver",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("racing_events", "eligibility")
