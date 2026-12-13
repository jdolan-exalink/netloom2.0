"""Remember which devices were switched off together with their owner

Re-enabling a user brings back only the devices that were disabled with the
account, not the ones an admin disabled or revoked on purpose.

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-12-13
"""
import sqlalchemy as sa
from alembic import op

revision = "d4e5f6a7b8c9"
down_revision = "c3d4e5f6a7b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("peers") as batch_op:
        batch_op.add_column(
            sa.Column("disabled_with_owner", sa.Boolean(), nullable=False, server_default=sa.false())
        )
    # Devices of users that are disabled today were switched off with the account.
    # Booleans are bound parameters: 1/0 on SQLite, TRUE/FALSE on PostgreSQL.
    op.execute(
        sa.text(
            "UPDATE peers SET disabled_with_owner = :yes "
            "WHERE is_enabled = :no AND revoked_at IS NULL AND user_id IN (SELECT id FROM users WHERE is_active = :no)"
        ).bindparams(yes=True, no=False)
    )


def downgrade() -> None:
    with op.batch_alter_table("peers") as batch_op:
        batch_op.drop_column("disabled_with_owner")
