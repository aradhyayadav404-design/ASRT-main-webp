"""Report scheduled task health across API and background processes."""

from alembic import op
import sqlalchemy as sa

revision = "e1ea541dc905"
down_revision = "d1ea541dc904"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "worker_heartbeats",
        sa.Column("task", sa.String(64), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("interval_seconds", sa.Integer(), nullable=False),
        sa.Column("processed", sa.Integer(), nullable=False),
    )


def downgrade():
    op.drop_table("worker_heartbeats")
