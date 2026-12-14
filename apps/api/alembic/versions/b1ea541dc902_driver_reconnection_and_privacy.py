"""Reserve disconnected Steam identities and require explicit provider link sharing."""

from alembic import op
import sqlalchemy as sa


revision = "b1ea541dc902"
down_revision = "a1ea541dc901"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("session_version", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("driver_profiles", sa.Column("steam_reconnect_hash", sa.String(64), nullable=True))
    op.add_column("driver_profiles", sa.Column("discord_membership_issue", sa.String(32), nullable=False, server_default=""))
    op.create_index("ix_driver_profiles_steam_reconnect_hash", "driver_profiles", ["steam_reconnect_hash"], unique=True)
    for provider in ("discord", "steam"):
        op.add_column("driver_profiles", sa.Column(
            f"share_{provider}_with_members", sa.Boolean(), nullable=False, server_default=sa.false()
        ))


def downgrade():
    # Reverting loses the only recovery identifier for disconnected drivers.
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM driver_profiles WHERE steam_reconnect_hash IS NOT NULL")):
        raise RuntimeError("Reconnect disconnected Steam accounts before downgrading.")
    for provider in ("steam", "discord"):
        op.drop_column("driver_profiles", f"share_{provider}_with_members")
    op.drop_index("ix_driver_profiles_steam_reconnect_hash", table_name="driver_profiles")
    op.drop_column("driver_profiles", "steam_reconnect_hash")
    op.drop_column("driver_profiles", "discord_membership_issue")
    op.drop_column("users", "session_version")
