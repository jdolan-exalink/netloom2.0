"""Split DNS: per-domain forwarding rules (dns_forwards)

Revision ID: 6b7c8d9e0f12
Revises: 5a6b7c8d9e01
Create Date: 2026-12-15
"""
import sqlalchemy as sa
from alembic import op

revision = "6b7c8d9e0f12"
down_revision = "5a6b7c8d9e01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dns_forwards",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("organizations.id"), nullable=False,
                  server_default=sa.text("1")),
        sa.Column("domain", sa.String(), nullable=False),
        sa.Column("servers", sa.String(), nullable=False),
        sa.Column("group_ids", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("org_id", "domain", name="uq_dns_forward_domain"),
    )
    op.create_index("ix_dns_forwards_org_id", "dns_forwards", ["org_id"])


def downgrade() -> None:
    op.drop_index("ix_dns_forwards_org_id", table_name="dns_forwards")
    op.drop_table("dns_forwards")
