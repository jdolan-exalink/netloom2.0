"""MDM/EDR integrations (docs/MDM-EDR.md)

* device_integrations: Intune, CrowdStrike, SentinelOne (pulled) and webhooks (pushed).
* device_compliance: what each one says about its devices, matched by serial or hostname.
* server_config.posture_managed (false): posture requires a compliant verdict.

Revision ID: c0d1e2f3a4b5
Revises: b9c0d1e2f3a4
Create Date: 2026-12-15
"""
import sqlalchemy as sa
from alembic import op

revision = "c0d1e2f3a4b5"
down_revision = "b9c0d1e2f3a4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "device_integrations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("config", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("secret", sa.Text(), nullable=True),
        sa.Column("token_hash", sa.String(), nullable=True, unique=True),
        sa.Column("last_sync_at", sa.DateTime(), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.String(), nullable=True),
        sa.Column("device_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "device_compliance",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("integration_id", sa.Integer(), sa.ForeignKey("device_integrations.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("external_id", sa.String(), nullable=False),
        sa.Column("hostname", sa.String(), nullable=True),
        sa.Column("host_norm", sa.String(), nullable=True),
        sa.Column("serial", sa.String(), nullable=True),
        sa.Column("serial_norm", sa.String(), nullable=True),
        sa.Column("compliant", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("detail", sa.String(), nullable=True),
        sa.Column("seen_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("integration_id", "external_id", name="uq_device_compliance_ext"),
    )
    op.create_index("ix_device_compliance_integration_id", "device_compliance", ["integration_id"])
    op.create_index("ix_device_compliance_serial", "device_compliance", ["serial_norm"])
    op.create_index("ix_device_compliance_host", "device_compliance", ["host_norm"])
    op.add_column("server_config", sa.Column("posture_managed", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table("server_config") as batch:
        batch.drop_column("posture_managed")
    op.drop_table("device_compliance")
    op.drop_table("device_integrations")
