"""Client-managed WireGuard keys: the device keeps its private key, the server only its public key

Revision ID: a7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-12-13
"""
import sqlalchemy as sa
from alembic import op

revision = "a7b8c9d0e1f2"
down_revision = "f6a7b8c9d0e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("peers") as batch_op:
        batch_op.add_column(sa.Column("key_source", sa.String(), nullable=False, server_default="server"))
        batch_op.add_column(sa.Column("key_rotated_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("peers") as batch_op:
        batch_op.drop_column("key_rotated_at")
        batch_op.drop_column("key_source")
