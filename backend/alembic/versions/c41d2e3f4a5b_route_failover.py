"""Route failover: a backup site per network

* networks.backup_peer_id: the site that takes the network when the primary has no tunnel.
* networks.failover_from_peer_id: the primary while the backup is in use (NULL = on the primary).
* networks.failover_at, networks.primary_up_since: when it failed over; since when the primary
  is back (failback after 5 stable minutes).

Revision ID: c41d2e3f4a5b
Revises: b31c2d3e4f5a
Create Date: 2026-12-15
"""
import sqlalchemy as sa
from alembic import op

revision = "c41d2e3f4a5b"
down_revision = "b31c2d3e4f5a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("networks") as batch:
        batch.add_column(sa.Column("backup_peer_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("failover_from_peer_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("failover_at", sa.DateTime(), nullable=True))
        batch.add_column(sa.Column("primary_up_since", sa.DateTime(), nullable=True))
        batch.create_foreign_key("fk_networks_backup_peer", "peers", ["backup_peer_id"], ["id"], ondelete="SET NULL")
        batch.create_foreign_key("fk_networks_failover_from_peer", "peers", ["failover_from_peer_id"], ["id"],
                                 ondelete="SET NULL")


def downgrade() -> None:
    with op.batch_alter_table("networks") as batch:
        batch.drop_constraint("fk_networks_failover_from_peer", type_="foreignkey")
        batch.drop_constraint("fk_networks_backup_peer", type_="foreignkey")
        batch.drop_column("primary_up_since")
        batch.drop_column("failover_at")
        batch.drop_column("failover_from_peer_id")
        batch.drop_column("backup_peer_id")
