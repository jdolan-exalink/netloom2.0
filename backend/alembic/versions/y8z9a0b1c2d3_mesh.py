"""mesh MVP: server switch and per-device candidates

Revision ID: y8z9a0b1c2d3
Revises: x7y8z9a0b1c2
Create Date: 2026-12-01
"""
import sqlalchemy as sa
from alembic import op

revision = "y8z9a0b1c2d3"
down_revision = "x7y8z9a0b1c2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("server_config", sa.Column("mesh_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("peers", sa.Column("mesh_listen_port", sa.Integer(), nullable=True))
    op.add_column("peers", sa.Column("mesh_local_endpoints", sa.String(), nullable=True))
    op.add_column("peers", sa.Column("mesh_reported_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("peers") as b:
        b.drop_column("mesh_reported_at")
        b.drop_column("mesh_local_endpoints")
        b.drop_column("mesh_listen_port")
    with op.batch_alter_table("server_config") as b:
        b.drop_column("mesh_enabled")
