"""SCIM 2.0 provisioning

* scim_tokens, scim_groups, scim_group_members
* users.scim_id / users.scim_external_id

Revision ID: f71a2b3c4d5e
Revises: e61f0a1b2c3d
Create Date: 2026-12-15
"""
import sqlalchemy as sa
from alembic import op

revision = "f71a2b3c4d5e"
down_revision = "e61f0a1b2c3d"
branch_labels = None
depends_on = None


def _org():
    return sa.Column("org_id", sa.Integer(), sa.ForeignKey("organizations.id"), nullable=False,
                     server_default=sa.text("1"))


def upgrade() -> None:
    op.create_table(
        "scim_tokens",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        _org(),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("prefix", sa.String(), nullable=False),
        sa.Column("token_hash", sa.String(), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_scim_tokens_org_id", "scim_tokens", ["org_id"])
    op.create_table(
        "scim_groups",
        sa.Column("id", sa.String(), primary_key=True),
        _org(),
        sa.Column("display_name", sa.String(), nullable=False),
        sa.Column("external_id", sa.String(), nullable=True),
        sa.Column("peer_group_id", sa.Integer(),
                  sa.ForeignKey("peer_groups.id", ondelete="SET NULL", name="fk_scim_groups_peer_group"),
                  nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_scim_groups_org_id", "scim_groups", ["org_id"])
    op.create_table(
        "scim_group_members",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("scim_group_id", sa.String(), sa.ForeignKey("scim_groups.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.UniqueConstraint("scim_group_id", "user_id", name="uq_scim_group_member"),
    )
    op.create_index("ix_scim_group_members_scim_group_id", "scim_group_members", ["scim_group_id"])
    op.create_index("ix_scim_group_members_user_id", "scim_group_members", ["user_id"])
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("scim_id", sa.String(), nullable=True))
        batch.add_column(sa.Column("scim_external_id", sa.String(), nullable=True))
        batch.create_unique_constraint("uq_users_scim_id", ["scim_id"])


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_constraint("uq_users_scim_id", type_="unique")
        batch.drop_column("scim_external_id")
        batch.drop_column("scim_id")
    op.drop_table("scim_group_members")
    op.drop_table("scim_groups")
    op.drop_table("scim_tokens")
