"""Users remember when their sessions were revoked

* users.sessions_revoked_at (nullable): set by revoke_all_user_tokens (password change or
  reset, deactivation). Client access tokens issued before it are refused by the client API
  and the events socket. SQLite: plain ADD COLUMN.

Revision ID: c41d2e3f4a5b
Revises: b31c2d3e4f5a
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op

revision = "c41d2e3f4a5b"
down_revision = "b31c2d3e4f5a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("sessions_revoked_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_column("sessions_revoked_at")
