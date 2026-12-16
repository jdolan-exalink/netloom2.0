"""Domain destinations in resources (docs/DESTINOS-DOMINIO.md)

* ip_group_domains: a resource destination given by name (exact or `*.` wildcard), with the
  addresses the leader's job last resolved for it, the recently seen IPv4 (round-robin grace),
  the addresses it dropped and whether private answers from public DNS are trusted.

Revision ID: d0a1e5000001
Revises: 9057e0c40001
Create Date: 2026-12-16
"""
import sqlalchemy as sa
from alembic import op

revision = "d0a1e5000001"
down_revision = "9057e0c40001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ip_group_domains",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("ip_group_id", sa.Integer(), sa.ForeignKey("ip_groups.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("protocol", sa.String(), nullable=True),
        sa.Column("port_start", sa.Integer(), nullable=True),
        sa.Column("port_end", sa.Integer(), nullable=True),
        sa.Column("label", sa.String(), nullable=True),
        sa.Column("resolved_ips", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(), nullable=True),
        sa.Column("next_resolve_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.String(), nullable=True),
        sa.Column("trust_public_private", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("seen_ips", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("dropped_ips", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("ip_group_id", "name", "protocol", "port_start", "port_end", name="uq_ip_group_domain"),
    )
    op.create_index("ix_ip_group_domains_ip_group_id", "ip_group_domains", ["ip_group_id"])


def downgrade() -> None:
    op.drop_index("ix_ip_group_domains_ip_group_id", table_name="ip_group_domains")
    op.drop_table("ip_group_domains")
