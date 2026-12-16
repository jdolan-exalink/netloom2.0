"""Event export to SIEMs (docs/SIEM.md)

* event_export_destinations: webhooks and syslog servers (secrets encrypted with secret_box).
* event_export_outbox: one row per event and destination, drained by the leader.

Revision ID: 51e400000001
Revises: 9057e0c40001
Create Date: 2026-12-16
"""
import sqlalchemy as sa
from alembic import op

revision = "51e400000001"
down_revision = "9057e0c40001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "event_export_destinations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("config", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("header_value", sa.Text(), nullable=True),
        sa.Column("hmac_secret", sa.Text(), nullable=True),
        sa.Column("org_ids", sa.Text(), nullable=True),
        sa.Column("action_prefixes", sa.Text(), nullable=True),
        sa.Column("connection_events", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("last_success_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.String(), nullable=True),
        sa.Column("last_error_at", sa.DateTime(), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("dropped_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "event_export_outbox",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("destination_id", sa.Integer(),
                  sa.ForeignKey("event_export_destinations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event", sa.Text(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("delivered_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.String(), nullable=True),
    )
    op.create_index("ix_event_export_outbox_due", "event_export_outbox",
                    ["destination_id", "status", "next_attempt_at"])
    op.create_index("ix_event_export_outbox_status_created", "event_export_outbox", ["status", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_event_export_outbox_status_created", table_name="event_export_outbox")
    op.drop_index("ix_event_export_outbox_due", table_name="event_export_outbox")
    op.drop_table("event_export_outbox")
    op.drop_table("event_export_destinations")
