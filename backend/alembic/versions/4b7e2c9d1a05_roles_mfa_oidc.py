"""Dashboard roles, TOTP second factor and OpenID Connect sign-in

Revision ID: 4b7e2c9d1a05
Revises: d0e1f2a3b4c5
Create Date: 2026-12-13
"""
import sqlalchemy as sa
from alembic import op

revision = "4b7e2c9d1a05"
down_revision = "d0e1f2a3b4c5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(sa.Column("role", sa.String(), nullable=False, server_default="admin"))
        batch_op.add_column(sa.Column("totp_secret", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("totp_enabled", sa.Boolean(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("recovery_codes", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("oidc_subject", sa.String(), nullable=True))
    with op.batch_alter_table("server_config") as batch_op:
        batch_op.add_column(sa.Column("oidc_enabled", sa.Boolean(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("oidc_issuer", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("oidc_client_id", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("oidc_client_secret", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("oidc_button_label", sa.String(), nullable=True))
        batch_op.add_column(sa.Column("mfa_required", sa.Boolean(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("server_config") as batch_op:
        for c in ("mfa_required", "oidc_button_label", "oidc_client_secret", "oidc_client_id", "oidc_issuer", "oidc_enabled"):
            batch_op.drop_column(c)
    with op.batch_alter_table("users") as batch_op:
        for c in ("oidc_subject", "recovery_codes", "totp_enabled", "totp_secret", "role"):
            batch_op.drop_column(c)
