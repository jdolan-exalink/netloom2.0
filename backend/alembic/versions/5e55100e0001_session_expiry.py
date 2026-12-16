"""Device session expiry

* server_config.session_expiry_days (NULL: off).
* peers: session_started_at (last interactive sign-in), session_expired, session_expiry_exempt.

Revision ID: 5e55100e0001
Revises: c0d1e2f3a4b5
Create Date: 2026-12-16
"""
import sqlalchemy as sa
from alembic import op

revision = "5e55100e0001"
down_revision = "c0d1e2f3a4b5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("server_config", sa.Column("session_expiry_days", sa.Integer(), nullable=True))
    op.add_column("peers", sa.Column("session_started_at", sa.DateTime(), nullable=True))
    op.add_column("peers", sa.Column("session_expired", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("peers", sa.Column("session_expiry_exempt", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table("peers") as batch:
        for name in ("session_expiry_exempt", "session_expired", "session_started_at"):
            batch.drop_column(name)
    with op.batch_alter_table("server_config") as batch:
        batch.drop_column("session_expiry_days")
