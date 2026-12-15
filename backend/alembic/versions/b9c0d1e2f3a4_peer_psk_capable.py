"""Post-quantum: peers remember whether their app applies preshared keys

* peers.psk_capable (false): set by the first heartbeat that declares "psk"
  (docs/POST-QUANTUM.md); only those devices get a preshared key.

Revision ID: b9c0d1e2f3a4
Revises: a81b2c3d4e5f
Create Date: 2026-12-15
"""
import sqlalchemy as sa
from alembic import op

revision = "b9c0d1e2f3a4"
down_revision = "a81b2c3d4e5f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("peers", sa.Column("psk_capable", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table("peers") as batch:
        batch.drop_column("psk_capable")
