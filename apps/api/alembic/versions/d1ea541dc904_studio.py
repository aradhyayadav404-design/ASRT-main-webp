"""Private content revisions and optional durable media storage."""

from alembic import op
import sqlalchemy as sa

revision = "d1ea541dc904"
down_revision = "c1ea541dc903"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "studio_revisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("resource", sa.String(100), nullable=False),
        sa.Column("stage", sa.String(16), nullable=False),
        sa.Column("content", sa.JSON(), nullable=False),
        sa.Column("author_id", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_studio_revisions_resource", "studio_revisions", ["resource"])
    op.add_column("media_assets", sa.Column("payload", sa.LargeBinary()))
    op.create_index("ix_event_entries_event_status", "event_entries", ["event_id", "status"])
    op.create_index("ix_news_articles_status_time", "news_articles", ["status", "published_at"])


def downgrade():
    op.drop_index("ix_news_articles_status_time", table_name="news_articles")
    op.drop_index("ix_event_entries_event_status", table_name="event_entries")
    op.drop_column("media_assets", "payload")
    op.drop_table("studio_revisions")
