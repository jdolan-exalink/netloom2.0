"""Give every existing person the default "All" group

People created before the default-group rule had no group membership, so devices
they created later were left without any access. New accounts get the grant on
creation; this backfills the ones that already exist.

Revision ID: b1c2d3e4f5a7
Revises: z9a0b1c2d3e4
Create Date: 2026-12-10
"""
import sqlalchemy as sa
from alembic import op

revision = "b1c2d3e4f5a7"
down_revision = "z9a0b1c2d3e4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    all_group_id = bind.execute(
        sa.text("SELECT id FROM peer_groups WHERE name = 'All'")
    ).scalar()
    if all_group_id is None:
        bind.execute(
            sa.text(
                "INSERT INTO peer_groups (name, description, is_active) "
                "VALUES ('All', 'All peers — default access', :active)"
            ),
            {"active": True},
        )
        all_group_id = bind.execute(
            sa.text("SELECT id FROM peer_groups WHERE name = 'All'")
        ).scalar()

    # Only people with no memberships at all: explicit choices are respected.
    bind.execute(
        sa.text(
            "INSERT INTO user_groups (user_id, group_id) "
            "SELECT u.id, :group_id FROM users u "
            "WHERE NOT EXISTS (SELECT 1 FROM user_groups ug WHERE ug.user_id = u.id)"
        ),
        {"group_id": all_group_id},
    )


def downgrade() -> None:
    # Data backfill: leaving the memberships in place is harmless and reversible by hand.
    pass
