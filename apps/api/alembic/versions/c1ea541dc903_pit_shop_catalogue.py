"""Add Pit Shop category controls, descriptions and explicit feed refresh state."""

from alembic import op
import sqlalchemy as sa

revision = "c1ea541dc903"
down_revision = "b1ea541dc902"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "product_categories",
        sa.Column("key", sa.String(48), primary_key=True),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("note", sa.String(240), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.add_column("canonical_products", sa.Column("description", sa.Text(), nullable=False, server_default=""))
    op.add_column("retailer_offers", sa.Column("feed_unavailable", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("retailer_integrations", sa.Column("auto_refresh", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("retailer_integrations", sa.Column("last_attempt_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("retailer_integrations", "last_attempt_at")
    op.drop_column("retailer_integrations", "auto_refresh")
    op.drop_column("retailer_offers", "feed_unavailable")
    op.drop_column("canonical_products", "description")
    op.drop_table("product_categories")
