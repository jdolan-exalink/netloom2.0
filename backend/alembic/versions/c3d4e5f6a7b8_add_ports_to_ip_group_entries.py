"""Add protocol and port range to resource entries

A resource entry can now be a whole destination (host or CIDR) or a destination
limited to a TCP/UDP port or port range.

Revision ID: c3d4e5f6a7b8
Revises: b1c2d3e4f5a7
Create Date: 2026-12-10
"""
import sqlalchemy as sa
from alembic import op

revision = "c3d4e5f6a7b8"
down_revision = "b1c2d3e4f5a7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("ip_group_entries") as batch_op:
        batch_op.drop_constraint("uq_ip_group_entry", type_="unique")
        batch_op.add_column(sa.Column("protocol", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("port_start", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("port_end", sa.Integer(), nullable=True))
        batch_op.create_unique_constraint(
            "uq_ip_group_entry",
            ["ip_group_id", "ip_address", "protocol", "port_start", "port_end"],
        )


def downgrade() -> None:
    with op.batch_alter_table("ip_group_entries") as batch_op:
        batch_op.drop_constraint("uq_ip_group_entry", type_="unique")
        batch_op.drop_column("port_end")
        batch_op.drop_column("port_start")
        batch_op.drop_column("protocol")
        batch_op.create_unique_constraint(
            "uq_ip_group_entry",
            ["ip_group_id", "ip_address"],
        )
