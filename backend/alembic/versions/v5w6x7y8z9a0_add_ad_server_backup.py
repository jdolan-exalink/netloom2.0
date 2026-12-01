"""add server_config.ad_server_backup (model had it, no migration created it)

Revision ID: v5w6x7y8z9a0
Revises: u4v5w6x7y8z9
Create Date: 2026-11-30
"""
import sqlalchemy as sa
from alembic import op

revision = "v5w6x7y8z9a0"
down_revision = "u4v5w6x7y8z9"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    return column in {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    # Idempotent: some installs may have added the column by hand.
    if not _has_column("server_config", "ad_server_backup"):
        op.add_column("server_config", sa.Column("ad_server_backup", sa.String(), nullable=True))


def downgrade() -> None:
    if _has_column("server_config", "ad_server_backup"):
        with op.batch_alter_table("server_config") as batch_op:
            batch_op.drop_column("ad_server_backup")
