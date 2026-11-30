"""add_actor_device_id_to_audit_log

Revision ID: 6a6cdfe0544f
Revises: a3b4c5d6e7f8
Create Date: 2026-04-02
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '6a6cdfe0544f'
down_revision: Union[str, None] = 'b4c5d6e7f8a9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Batch mode: SQLite cannot add a foreign key to an existing table.
    with op.batch_alter_table('audit_log') as batch_op:
        batch_op.add_column(sa.Column('actor_device_id', sa.Integer(), nullable=True))
        batch_op.create_foreign_key('fk_audit_log_actor_device_id', 'devices', ['actor_device_id'], ['id'])


def downgrade() -> None:
    with op.batch_alter_table('audit_log') as batch_op:
        batch_op.drop_constraint('fk_audit_log_actor_device_id', type_='foreignkey')
        batch_op.drop_column('actor_device_id')
