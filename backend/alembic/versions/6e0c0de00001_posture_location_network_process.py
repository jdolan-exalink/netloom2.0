"""Posture by location, network range and running process (docs/CLIENT_API.md, "Device posture")

* posture_checks.location, .network, .processes: the new optional requirements (JSON).
* peers.public_ip, .public_ip_source, .public_ip_at: the public source IP the hub sees.

Revision ID: 6e0c0de00001
Revises: 9057e0c40001
Create Date: 2026-12-16
"""
import sqlalchemy as sa
from alembic import op

revision = "6e0c0de00001"
down_revision = "9057e0c40001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("posture_checks") as batch:
        batch.add_column(sa.Column("location", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("network", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("processes", sa.JSON(), nullable=True))
    with op.batch_alter_table("peers") as batch:
        batch.add_column(sa.Column("public_ip", sa.String(), nullable=True))
        batch.add_column(sa.Column("public_ip_source", sa.String(), nullable=True))
        batch.add_column(sa.Column("public_ip_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("peers") as batch:
        batch.drop_column("public_ip_at")
        batch.drop_column("public_ip_source")
        batch.drop_column("public_ip")
    with op.batch_alter_table("posture_checks") as batch:
        batch.drop_column("processes")
        batch.drop_column("network")
        batch.drop_column("location")
