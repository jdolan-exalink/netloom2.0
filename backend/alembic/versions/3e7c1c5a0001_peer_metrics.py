"""Per-device metrics: traffic and connection history (docs/superpowers/specs/2026-12-16-metricas-por-equipo-design.md)

* peer_metric_samples: one row per device and sample (connected or with traffic), kept 48 h.
* peer_metric_hourly: hourly rollups, kept 30 days.

Revision ID: 3e7c1c5a0001
Revises: 9057e0c40001
Create Date: 2026-12-16
"""
import sqlalchemy as sa
from alembic import op

revision = "3e7c1c5a0001"
down_revision = "9057e0c40001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "peer_metric_samples",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("peer_id", sa.Integer(), sa.ForeignKey("peers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ts", sa.DateTime(), nullable=False),
        sa.Column("rx_bytes", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("tx_bytes", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("connected", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_peer_metric_samples_peer_ts", "peer_metric_samples", ["peer_id", "ts"])
    op.create_index("ix_peer_metric_samples_ts", "peer_metric_samples", ["ts"])
    op.create_table(
        "peer_metric_hourly",
        sa.Column("peer_id", sa.Integer(), sa.ForeignKey("peers.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("hour", sa.DateTime(), primary_key=True),
        sa.Column("rx_bytes", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("tx_bytes", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("connected_samples", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("samples", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.create_index("ix_peer_metric_hourly_hour", "peer_metric_hourly", ["hour"])


def downgrade() -> None:
    op.drop_table("peer_metric_hourly")
    op.drop_table("peer_metric_samples")
