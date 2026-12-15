"""Device posture

* server_config: posture_mode (warn|enforce, default warn), posture_disk_encryption,
  posture_antivirus, posture_firewall (off), posture_min_os (JSON per platform).
* peers: posture_report, posture_reported_at, posture_status, posture_failures, posture_exempt.
* networks.remediation: reachable by devices in quarantine.

Revision ID: f71a2b3c4d5e
Revises: e61f2a3b4c5d
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op

revision = "f71a2b3c4d5e"
down_revision = "e61f2a3b4c5d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("server_config", sa.Column("posture_mode", sa.String(), nullable=False, server_default="warn"))
    for name in ("posture_disk_encryption", "posture_antivirus", "posture_firewall"):
        op.add_column("server_config", sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("server_config", sa.Column("posture_min_os", sa.String(), nullable=True))
    op.add_column("peers", sa.Column("posture_report", sa.Text(), nullable=True))
    op.add_column("peers", sa.Column("posture_reported_at", sa.DateTime(), nullable=True))
    op.add_column("peers", sa.Column("posture_status", sa.String(), nullable=True))
    op.add_column("peers", sa.Column("posture_failures", sa.Text(), nullable=True))
    op.add_column("peers", sa.Column("posture_exempt", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("networks", sa.Column("remediation", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table("networks") as batch:
        batch.drop_column("remediation")
    with op.batch_alter_table("peers") as batch:
        for name in ("posture_exempt", "posture_failures", "posture_status", "posture_reported_at", "posture_report"):
            batch.drop_column(name)
    with op.batch_alter_table("server_config") as batch:
        for name in ("posture_min_os", "posture_firewall", "posture_antivirus", "posture_disk_encryption", "posture_mode"):
            batch.drop_column(name)
