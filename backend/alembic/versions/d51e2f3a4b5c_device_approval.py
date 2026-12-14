"""Device approval

* server_config.device_approval_required (default off): new devices and new keys at login
  wait for an admin.
* peers.approval_status ("approved" | "pending", existing devices: approved) and
  peers.pending_public_key (a new key waiting for approval; the old one keeps working).
* enrollment_keys.preapproved (default on): machines joining with the key skip approval.
* refresh_tokens.device_key (nullable): the public key a client session was opened with.
SQLite: plain ADD COLUMN.

Revision ID: d51e2f3a4b5c
Revises: b31c2d3e4f5a
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op

revision = "d51e2f3a4b5c"
down_revision = "b31c2d3e4f5a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("server_config", sa.Column("device_approval_required", sa.Boolean(), nullable=False,
                                             server_default="0"))
    op.add_column("peers", sa.Column("approval_status", sa.String(), nullable=False, server_default="approved"))
    op.add_column("peers", sa.Column("pending_public_key", sa.String(), nullable=True))
    op.add_column("enrollment_keys", sa.Column("preapproved", sa.Boolean(), nullable=False, server_default="1"))
    op.add_column("refresh_tokens", sa.Column("device_key", sa.String(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("refresh_tokens") as batch:
        batch.drop_column("device_key")
    with op.batch_alter_table("enrollment_keys") as batch:
        batch.drop_column("preapproved")
    with op.batch_alter_table("peers") as batch:
        batch.drop_column("pending_public_key")
        batch.drop_column("approval_status")
    with op.batch_alter_table("server_config") as batch:
        batch.drop_column("device_approval_required")
