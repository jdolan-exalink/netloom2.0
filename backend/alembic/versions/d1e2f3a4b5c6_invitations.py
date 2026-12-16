"""Email invitations and SMTP settings (docs/INVITACIONES.md)

* invitations: who was invited, with which role and groups; token stored hashed.
* server_config.smtp_*: optional outgoing email; server_config.public_url: address for links.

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
        "invitations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("organizations.id"), nullable=False,
                  server_default=sa.text("1")),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("group_ids", sa.Text(), nullable=False),
        sa.Column("language", sa.String(), nullable=False),
        sa.Column("token_hash", sa.String(), nullable=False, unique=True),
        sa.Column("created_by", sa.Integer(),
                  sa.ForeignKey("users.id", ondelete="SET NULL", name="fk_invitations_created_by"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("accepted_at", sa.DateTime(), nullable=True),
        sa.Column("accepted_user_id", sa.Integer(),
                  sa.ForeignKey("users.id", ondelete="SET NULL", name="fk_invitations_accepted_user"), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("email_sent_at", sa.DateTime(), nullable=True),
        sa.Column("email_error", sa.String(), nullable=True),
    )
    op.create_index("ix_invitations_org_id", "invitations", ["org_id"])
    op.create_index("ix_invitations_email", "invitations", ["email"])
    with op.batch_alter_table("server_config") as batch:
        batch.add_column(sa.Column("smtp_host", sa.String(), nullable=True))
        batch.add_column(sa.Column("smtp_port", sa.Integer(), nullable=False, server_default="587"))
        batch.add_column(sa.Column("smtp_tls", sa.String(), nullable=False, server_default="starttls"))
        batch.add_column(sa.Column("smtp_username", sa.String(), nullable=True))
        batch.add_column(sa.Column("smtp_password", sa.String(), nullable=True))
        batch.add_column(sa.Column("smtp_from", sa.String(), nullable=True))
        batch.add_column(sa.Column("public_url", sa.String(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("server_config") as batch:
        for col in ("public_url", "smtp_from", "smtp_password", "smtp_username", "smtp_tls", "smtp_port", "smtp_host"):
            batch.drop_column(col)
    op.drop_index("ix_invitations_email", table_name="invitations")
    op.drop_index("ix_invitations_org_id", table_name="invitations")
    op.drop_table("invitations")
