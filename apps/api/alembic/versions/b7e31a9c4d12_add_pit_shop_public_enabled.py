"""add_pit_shop_public_enabled

Revision ID: b7e31a9c4d12
Revises: a4f92c1d8e30
Create Date: 2026-12-09 04:40:00.000000

Adds owner-controlled global ASRT.co PIT SHOP Published/Hidden toggle to brand_settings.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b7e31a9c4d12"
down_revision: Union[str, None] = "a4f92c1d8e30"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("brand_settings") as batch_op:
        batch_op.add_column(
            sa.Column(
                "pit_shop_public_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("brand_settings") as batch_op:
        batch_op.drop_column("pit_shop_public_enabled")
