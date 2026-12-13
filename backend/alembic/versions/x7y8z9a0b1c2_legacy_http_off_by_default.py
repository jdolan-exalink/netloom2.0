"""Legacy HTTP client API (7771) off by default

In 1.x the "Enable HTTP API" switch was cosmetic (7771 was always on). In 2.0 the switch
really opens the port, so every server starts with it off; admins re-enable it in Ajustes
(with a warning) only while migrating 1.x clients.

Revision ID: x7y8z9a0b1c2
Revises: w6x7y8z9a0b1
Create Date: 2026-12-01
"""
import sqlalchemy as sa
from alembic import op

revision = "x7y8z9a0b1c2"
down_revision = "w6x7y8z9a0b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("server_config") as batch_op:
        batch_op.alter_column("api_http_enabled", existing_type=sa.Boolean(), existing_nullable=False, server_default=sa.false())
    op.execute(sa.text("UPDATE server_config SET api_http_enabled = :off").bindparams(off=False))


def downgrade() -> None:
    with op.batch_alter_table("server_config") as batch_op:
        batch_op.alter_column("api_http_enabled", existing_type=sa.Boolean(), existing_nullable=False, server_default=sa.true())
