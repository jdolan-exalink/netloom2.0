"""Multitenancy: organizations, org_id on tenant tables, users.is_superadmin

* organizations table with the Default organization (id 1, slug "default").
* org_id (NOT NULL, default 1, FK organizations.id, indexed) on every tenant table:
  every existing row lands in the Default organization through the column default.
* users.is_superadmin: true for every existing dashboard account (is_admin), so the
  current operators keep seeing and managing everything; their role still applies.
* peer_groups.name becomes unique per organization (each organization has its own "All").

SQLite: plain ADD COLUMN (no rebuild) for every table except peer_groups, whose
unnamed UNIQUE(name) can only go with a table rebuild (a handful of rows).
See docs/MULTITENANT.md.

Revision ID: f14a0b1c2d3e
Revises: c7d8e9f0a1b2
Create Date: 2026-12-13
"""
import sqlalchemy as sa
from alembic import op

revision = "f14a0b1c2d3e"
down_revision = "c7d8e9f0a1b2"
branch_labels = None
depends_on = None

TENANT_TABLES = (
    "users", "peers", "networks", "peer_groups", "policies", "ip_groups", "enrollment_keys", "devices",
    "router_targets", "overlays", "dns_records", "api_tokens", "alerts", "audit_log", "connection_logs",
)


def _sqlite() -> bool:
    return op.get_bind().dialect.name == "sqlite"


def upgrade() -> None:
    bind = op.get_bind()
    op.create_table(
        "organizations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(), nullable=False, unique=True),
        sa.Column("slug", sa.String(), nullable=False, unique=True),
        sa.Column("description", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    bind.execute(
        sa.text("INSERT INTO organizations (id, name, slug, description) VALUES (1, 'Default', 'default', :d)"),
        {"d": "Organización por defecto"},
    )
    if not _sqlite():
        bind.execute(sa.text("SELECT setval(pg_get_serial_sequence('organizations', 'id'), 1)"))

    # SQLite refuses ADD COLUMN ... REFERENCES with a non-NULL default only while foreign keys
    # are enforced (Alembic's connection does not enable them; checked to be safe).
    sqlite_fk_inline = _sqlite() and not bind.execute(sa.text("PRAGMA foreign_keys")).scalar()
    for table in TENANT_TABLES:
        if _sqlite():
            ref = " REFERENCES organizations (id)" if sqlite_fk_inline else ""
            op.execute(f"ALTER TABLE {table} ADD COLUMN org_id INTEGER NOT NULL DEFAULT 1{ref}")
        else:
            op.add_column(table, sa.Column("org_id", sa.Integer(), nullable=False, server_default=sa.text("1")))
            op.create_foreign_key(f"fk_{table}_org_id", table, "organizations", ["org_id"], ["id"])
        op.create_index(f"ix_{table}_org_id", table, ["org_id"])

    if _sqlite():
        op.execute("ALTER TABLE users ADD COLUMN is_superadmin BOOLEAN NOT NULL DEFAULT 0")
    else:
        op.add_column("users", sa.Column("is_superadmin", sa.Boolean(), nullable=False, server_default=sa.false()))
    # Existing dashboard accounts administer the whole installation, as they did before.
    bind.execute(sa.text("UPDATE users SET is_superadmin = :t WHERE is_admin = :t"), {"t": True})

    # Group names: unique per organization.
    if _sqlite():
        with op.batch_alter_table(
            "peer_groups", recreate="always",
            naming_convention={"uq": "uq_%(table_name)s_%(column_0_name)s"},
        ) as batch:
            batch.drop_constraint("uq_peer_groups_name", type_="unique")
            batch.create_unique_constraint("uq_peer_groups_org_name", ["org_id", "name"])
    else:
        for uc in sa.inspect(bind).get_unique_constraints("peer_groups"):
            if uc["column_names"] == ["name"]:
                op.drop_constraint(uc["name"], "peer_groups", type_="unique")
        op.create_unique_constraint("uq_peer_groups_org_name", "peer_groups", ["org_id", "name"])


def downgrade() -> None:
    # Fails when two organizations have a group with the same name: rename one first.
    if _sqlite():
        with op.batch_alter_table("peer_groups", recreate="always") as batch:
            batch.drop_constraint("uq_peer_groups_org_name", type_="unique")
            batch.create_unique_constraint("uq_peer_groups_name", ["name"])
    else:
        op.drop_constraint("uq_peer_groups_org_name", "peer_groups", type_="unique")
        op.create_unique_constraint("peer_groups_name_key", "peer_groups", ["name"])

    for table in TENANT_TABLES:
        op.drop_index(f"ix_{table}_org_id", table_name=table)
        if _sqlite():
            with op.batch_alter_table(table) as batch:
                batch.drop_column("org_id")
        else:
            op.drop_constraint(f"fk_{table}_org_id", table, type_="foreignkey")
            op.drop_column(table, "org_id")
    if _sqlite():
        with op.batch_alter_table("users") as batch:
            batch.drop_column("is_superadmin")
    else:
        op.drop_column("users", "is_superadmin")
    op.drop_table("organizations")
