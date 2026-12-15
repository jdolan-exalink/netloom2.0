"""Flow logs: connections opened by VPN devices (docs/FLOW-LOGS.md)

* flow_logs: one row per connection seen by conntrack on the hub.
* server_config.flow_logs_enabled (off) and flow_logs_retention_days (7).

Revision ID: a81b2c3d4e5f
Revises: 7c8d9e0f1a23
Create Date: 2026-12-15
"""
import sqlalchemy as sa
from alembic import op

revision = "a81b2c3d4e5f"
down_revision = "7c8d9e0f1a23"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "flow_logs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("organizations.id"), nullable=False, server_default=sa.text("1")),
        sa.Column("peer_id", sa.Integer(), sa.ForeignKey("peers.id", ondelete="SET NULL"), nullable=True),
        sa.Column("peer_name", sa.String(), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("protocol", sa.String(), nullable=False),
        sa.Column("src_ip", sa.String(), nullable=False),
        sa.Column("src_port", sa.Integer(), nullable=True),
        sa.Column("dst_ip", sa.String(), nullable=False),
        sa.Column("dst_port", sa.Integer(), nullable=True),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("ended_at", sa.DateTime(), nullable=True),
        sa.Column("bytes_out", sa.BigInteger(), nullable=True),
        sa.Column("bytes_in", sa.BigInteger(), nullable=True),
        sa.Column("packets_out", sa.BigInteger(), nullable=True),
        sa.Column("packets_in", sa.BigInteger(), nullable=True),
        sa.Column("sort_at", sa.DateTime(), nullable=False),
        sa.Column("ct_id", sa.BigInteger(), nullable=True),
    )
    op.create_index("ix_flow_logs_org_id", "flow_logs", ["org_id"])
    op.create_index("ix_flow_logs_org_sort", "flow_logs", ["org_id", "sort_at", "id"])
    op.create_index("ix_flow_logs_sort", "flow_logs", ["sort_at", "id"])
    op.create_index("ix_flow_logs_peer_id", "flow_logs", ["peer_id"])
    op.create_index("ix_flow_logs_dst_ip", "flow_logs", ["dst_ip"])
    op.create_index("ix_flow_logs_ct_id", "flow_logs", ["ct_id"])
    op.add_column("server_config", sa.Column("flow_logs_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("server_config", sa.Column("flow_logs_retention_days", sa.Integer(), nullable=False, server_default=sa.text("7")))


def downgrade() -> None:
    with op.batch_alter_table("server_config") as batch:
        batch.drop_column("flow_logs_retention_days")
        batch.drop_column("flow_logs_enabled")
    op.drop_table("flow_logs")
