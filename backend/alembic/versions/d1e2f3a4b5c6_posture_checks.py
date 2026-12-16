"""Posture checks per rule (docs/CLIENT_API.md, "Device posture")

* posture_checks: named requirements per organization (same meaning as server_config.posture_*).
* policy_posture_checks, group_network_access_posture_checks: the allow rules that require them.
* peers.posture_check_results: what each check made of the device's last report (JSON).

Revision ID: d1e2f3a4b5c6
Revises: c0d1e2f3a4b5
Create Date: 2026-12-16
"""
import sqlalchemy as sa
from alembic import op

revision = "d1e2f3a4b5c6"
down_revision = "c0d1e2f3a4b5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "posture_checks",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("organizations.id"), nullable=False,
                  server_default=sa.text("1")),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("description", sa.String(), nullable=True),
        sa.Column("min_os", sa.Text(), nullable=True),
        sa.Column("disk_encryption", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("antivirus", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("firewall", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("managed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("org_id", "name", name="uq_posture_checks_org_name"),
    )
    op.create_index("ix_posture_checks_org_id", "posture_checks", ["org_id"])
    op.create_table(
        "policy_posture_checks",
        sa.Column("policy_id", sa.Integer(), sa.ForeignKey("policies.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("posture_check_id", sa.Integer(), sa.ForeignKey("posture_checks.id", ondelete="CASCADE"),
                  primary_key=True),
    )
    op.create_index("ix_policy_posture_checks_posture_check_id", "policy_posture_checks", ["posture_check_id"])
    op.create_table(
        "group_network_access_posture_checks",
        sa.Column("access_id", sa.Integer(), sa.ForeignKey("group_network_access.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("posture_check_id", sa.Integer(), sa.ForeignKey("posture_checks.id", ondelete="CASCADE"),
                  primary_key=True),
    )
    op.create_index("ix_group_network_access_posture_checks_posture_check_id",
                    "group_network_access_posture_checks", ["posture_check_id"])
    op.add_column("peers", sa.Column("posture_check_results", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("peers") as batch:
        batch.drop_column("posture_check_results")
    op.drop_table("group_network_access_posture_checks")
    op.drop_table("policy_posture_checks")
    op.drop_table("posture_checks")
