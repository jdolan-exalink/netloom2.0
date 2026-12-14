"""Peers remember the NetLoom client version they run

* peers.client_version (nullable): taken from the client's User-Agent
  (``NETLoom/x.y.z``) on every heartbeat. NULL for routers, agents and clients
  that have not reported yet. SQLite: plain ADD COLUMN.

Revision ID: b31c2d3e4f5a
Revises: a21b0c1d2e3f
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op

revision = "b31c2d3e4f5a"
down_revision = "a21b0c1d2e3f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("peers", sa.Column("client_version", sa.String(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("peers") as batch:
        batch.drop_column("client_version")
