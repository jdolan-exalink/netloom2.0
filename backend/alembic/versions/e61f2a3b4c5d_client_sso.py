"""SSO for the desktop app

* server_config.oidc_redirect_uri: the panel's callback, saved with the SSO settings.
* server_config.oidc_client_autoprovision (default on): unknown people of an organization's
  email domain become VPN users at their first SSO sign-in from the app.
* client_sso_logins: SSO sign-ins of the app brokered by the hub.

Revision ID: e61f2a3b4c5d
Revises: d51e2f3a4b5c
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op

revision = "e61f2a3b4c5d"
down_revision = "d51e2f3a4b5c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("server_config", sa.Column("oidc_redirect_uri", sa.String(), nullable=True))
    op.add_column("server_config", sa.Column("oidc_client_autoprovision", sa.Boolean(), nullable=False,
                                             server_default="1"))
    op.create_table(
        "client_sso_logins",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("secret_hash", sa.String(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("nonce", sa.String(), nullable=False),
        sa.Column("verifier", sa.String(), nullable=False),
        sa.Column("public_key", sa.String(), nullable=True),
        sa.Column("os", sa.String(), nullable=True),
        sa.Column("start_ip", sa.String(), nullable=True),
        sa.Column("user_code_hash", sa.String(), nullable=False),
        sa.Column("confirm_hash", sa.String(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("message", sa.String(), nullable=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("client_sso_logins")
    with op.batch_alter_table("server_config") as batch:
        batch.drop_column("oidc_client_autoprovision")
        batch.drop_column("oidc_redirect_uri")
