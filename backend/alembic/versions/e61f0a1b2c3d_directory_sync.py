"""Directory sync with Active Directory

* server_config.ad_sync_enabled / ad_sync_interval_minutes / ad_sync_last_at / ad_sync_last_result
* users.disabled_by_sync: the sync switched the account off (only those are switched back on)

Revision ID: e61f0a1b2c3d
Revises: b31c2d3e4f5a
Create Date: 2026-12-15
"""
import sqlalchemy as sa
from alembic import op

revision = "e61f0a1b2c3d"
down_revision = "b31c2d3e4f5a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("server_config") as batch:
        batch.add_column(sa.Column("ad_sync_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch.add_column(sa.Column("ad_sync_interval_minutes", sa.Integer(), nullable=False, server_default="60"))
        batch.add_column(sa.Column("ad_sync_last_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("ad_sync_last_result", sa.Text(), nullable=True))
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("disabled_by_sync", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_column("disabled_by_sync")
    with op.batch_alter_table("server_config") as batch:
        batch.drop_column("ad_sync_last_result")
        batch.drop_column("ad_sync_last_at")
        batch.drop_column("ad_sync_interval_minutes")
        batch.drop_column("ad_sync_enabled")
