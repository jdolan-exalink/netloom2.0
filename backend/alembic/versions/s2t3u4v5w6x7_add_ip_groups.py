"""add ip groups and dest_ip_group_id to policies

Revision ID: s2t3u4v5w6x7
Revises: n7o8p9q0r1s2
Create Date: 2026-04-03
"""
from alembic import op
import sqlalchemy as sa

revision = "s2t3u4v5w6x7"
down_revision = "n7o8p9q0r1s2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ip_groups",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("network_id", sa.Integer(), sa.ForeignKey("networks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("description", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now(), onupdate=sa.func.now()),
        sa.UniqueConstraint("name", name="uq_ip_group_name"),
    )

    op.create_table(
        "ip_group_entries",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("ip_group_id", sa.Integer(), sa.ForeignKey("ip_groups.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ip_address", sa.String(), nullable=False),
        sa.Column("label", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("ip_group_id", "ip_address", name="uq_ip_group_entry"),
    )

    # Batch mode: SQLite cannot add foreign keys or drop/create constraints in place.
    with op.batch_alter_table("policies") as batch_op:
        batch_op.add_column(sa.Column("dest_ip_group_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key("fk_policies_dest_ip_group_id", "ip_groups", ["dest_ip_group_id"], ["id"], ondelete="CASCADE")
        batch_op.drop_constraint("uq_policy_source_dest_direction", type_="unique")
        batch_op.create_unique_constraint("uq_policy_source_dest_direction", ["source_group_id", "dest_group_id", "dest_ip_group_id", "direction"])


def downgrade() -> None:
    with op.batch_alter_table("policies") as batch_op:
        batch_op.drop_constraint("uq_policy_source_dest_direction", type_="unique")
        batch_op.create_unique_constraint("uq_policy_source_dest_direction", ["source_group_id", "dest_group_id", "direction"])

    with op.batch_alter_table("policies") as batch_op:
        batch_op.drop_constraint("fk_policies_dest_ip_group_id", type_="foreignkey")
        batch_op.drop_column("dest_ip_group_id")
    op.drop_table("ip_group_entries")
    op.drop_table("ip_groups")
