"""Multi-network: extra WireGuard overlays (wg1, wg2, ...) and peers.overlay_id

The existing interface in server_config stays the implicit default overlay: every
existing peer keeps overlay_id NULL, so nothing about wg0 changes.

Revision ID: c7d8e9f0a1b2
Revises: 4b7e2c9d1a05
Create Date: 2026-12-13
"""
import sqlalchemy as sa
from alembic import op

revision = "c7d8e9f0a1b2"
down_revision = "4b7e2c9d1a05"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "overlays",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(), nullable=False, unique=True),
        sa.Column("interface_name", sa.String(), nullable=False, unique=True),
        sa.Column("subnet", sa.String(), nullable=False, unique=True),
        sa.Column("address", sa.String(), nullable=False),
        sa.Column("listen_port", sa.Integer(), nullable=False, unique=True),
        sa.Column("private_key", sa.String(), nullable=False),
        sa.Column("public_key", sa.String(), nullable=False),
        sa.Column("mtu", sa.Integer(), nullable=True),
        sa.Column("dns", sa.String(), nullable=True),
        sa.Column("endpoint", sa.String(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("isolated", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("description", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    if op.get_bind().dialect.name == "sqlite":
        # A nullable column with an inline REFERENCES is a plain ALTER TABLE on SQLite:
        # the peers table (live production data) is not rebuilt.
        op.execute("ALTER TABLE peers ADD COLUMN overlay_id INTEGER REFERENCES overlays (id) ON DELETE RESTRICT")
    else:
        op.add_column("peers", sa.Column("overlay_id", sa.Integer(), nullable=True))
        op.create_foreign_key("fk_peers_overlay_id", "peers", "overlays", ["overlay_id"], ["id"], ondelete="RESTRICT")
    op.create_index("ix_peers_overlay_id", "peers", ["overlay_id"])


def downgrade() -> None:
    op.drop_index("ix_peers_overlay_id", table_name="peers")
    if op.get_bind().dialect.name == "sqlite":
        with op.batch_alter_table("peers") as batch_op:
            batch_op.drop_column("overlay_id")
    else:
        op.drop_constraint("fk_peers_overlay_id", "peers", type_="foreignkey")
        op.drop_column("peers", "overlay_id")
    op.drop_table("overlays")
