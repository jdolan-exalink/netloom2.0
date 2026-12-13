"""Internal DNS (records, settings) and internet gateway peer

Revision ID: f2a3b4c5d6e7
Revises: c9d0e1f2a3b4
Create Date: 2026-12-13
"""
import sqlalchemy as sa
from alembic import op

revision = "f2a3b4c5d6e7"
down_revision = "c9d0e1f2a3b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dns_records",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(), nullable=False, unique=True),
        sa.Column("address", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    with op.batch_alter_table("server_config") as batch_op:
        batch_op.add_column(sa.Column("dns_enabled", sa.Boolean(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("dns_upstream", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("exit_peer_id", sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("server_config") as batch_op:
        batch_op.drop_column("exit_peer_id")
        batch_op.drop_column("dns_upstream")
        batch_op.drop_column("dns_enabled")
    op.drop_table("dns_records")
