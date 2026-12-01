"""server_config.last_config_changed_at gets the server default the model declares

Migration f9a0b1c2d3e4 made the column NOT NULL without a default, so creating the
server config on a freshly migrated database failed.

Revision ID: w6x7y8z9a0b1
Revises: v5w6x7y8z9a0
Create Date: 2026-12-01
"""
import sqlalchemy as sa
from alembic import op

revision = "w6x7y8z9a0b1"
down_revision = "v5w6x7y8z9a0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("server_config") as batch_op:
        batch_op.alter_column(
            "last_config_changed_at",
            existing_type=sa.DateTime(),
            existing_nullable=False,
            server_default=sa.func.now(),
        )


def downgrade() -> None:
    with op.batch_alter_table("server_config") as batch_op:
        batch_op.alter_column(
            "last_config_changed_at",
            existing_type=sa.DateTime(),
            existing_nullable=False,
            server_default=None,
        )
