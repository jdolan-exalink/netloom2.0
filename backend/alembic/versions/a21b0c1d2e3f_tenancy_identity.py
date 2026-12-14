"""Tenancy identity: AD mappings and SSO email domains choose the organization,
enrollment keys choose the VPN network (overlay)

* ad_group_mappings.org_id (nullable, FK organizations.id): a person provisioned from AD
  lands in the organization of their matching mapping (NULL: Default, as before).
* organizations.email_domains (nullable, comma separated): SSO accounts created for a
  verified email of one of these domains land in that organization.
* enrollment_keys.overlay_id (nullable, FK overlays.id): machines enrolled with the key
  join that overlay (NULL: the default network, wg0, as before).

Every new column is nullable with no default, so every existing row keeps today's
behavior. SQLite: plain ADD COLUMN (no table rebuild). See docs/MULTITENANT.md.

Revision ID: a21b0c1d2e3f
Revises: f14a0b1c2d3e
Create Date: 2026-12-13
"""
import sqlalchemy as sa
from alembic import op

revision = "a21b0c1d2e3f"
down_revision = "f14a0b1c2d3e"
branch_labels = None
depends_on = None


def _sqlite() -> bool:
    return op.get_bind().dialect.name == "sqlite"


def upgrade() -> None:
    if _sqlite():
        # Nullable columns with an inline REFERENCES are a plain ALTER TABLE on SQLite.
        op.execute("ALTER TABLE ad_group_mappings ADD COLUMN org_id INTEGER "
                   "REFERENCES organizations (id) ON DELETE SET NULL")
        op.execute("ALTER TABLE organizations ADD COLUMN email_domains VARCHAR")
        op.execute("ALTER TABLE enrollment_keys ADD COLUMN overlay_id INTEGER "
                   "REFERENCES overlays (id) ON DELETE SET NULL")
    else:
        op.add_column("ad_group_mappings", sa.Column("org_id", sa.Integer(), nullable=True))
        op.create_foreign_key("fk_ad_group_mappings_org_id", "ad_group_mappings", "organizations",
                              ["org_id"], ["id"], ondelete="SET NULL")
        op.add_column("organizations", sa.Column("email_domains", sa.String(), nullable=True))
        op.add_column("enrollment_keys", sa.Column("overlay_id", sa.Integer(), nullable=True))
        op.create_foreign_key("fk_enrollment_keys_overlay_id", "enrollment_keys", "overlays",
                              ["overlay_id"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    if _sqlite():
        for table, column in (("enrollment_keys", "overlay_id"), ("organizations", "email_domains"),
                              ("ad_group_mappings", "org_id")):
            with op.batch_alter_table(table) as batch:
                batch.drop_column(column)
    else:
        op.drop_constraint("fk_enrollment_keys_overlay_id", "enrollment_keys", type_="foreignkey")
        op.drop_column("enrollment_keys", "overlay_id")
        op.drop_column("organizations", "email_domains")
        op.drop_constraint("fk_ad_group_mappings_org_id", "ad_group_mappings", type_="foreignkey")
        op.drop_column("ad_group_mappings", "org_id")
