"""router_targets: MikroTik / OPNsense routers managed over SSH

Revision ID: x7y8z9a0b1c2
Revises: w6x7y8z9a0b1
Create Date: 2026-12-01
"""
import sqlalchemy as sa
from alembic import op

revision = "x7y8z9a0b1c2"
down_revision = "w6x7y8z9a0b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "router_targets",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("peer_id", sa.Integer(), nullable=False),
        sa.Column("vendor", sa.String(), nullable=False),
        sa.Column("host", sa.String(), nullable=False),
        sa.Column("port", sa.Integer(), nullable=False, server_default="22"),
        sa.Column("username", sa.String(), nullable=False),
        sa.Column("auth_method", sa.String(), nullable=False, server_default="password"),
        sa.Column("secret_encrypted", sa.Text(), nullable=True),
        sa.Column("interface_name", sa.String(), nullable=False, server_default="netloom"),
        sa.Column("host_key_fingerprint", sa.String(), nullable=True),
        sa.Column("auto_sync", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("applied_revision", sa.Integer(), nullable=True),
        sa.Column("last_status", sa.String(), nullable=False, server_default="never"),
        sa.Column("last_message", sa.Text(), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["peer_id"], ["peers.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("peer_id"),
    )


def downgrade() -> None:
    op.drop_table("router_targets")
