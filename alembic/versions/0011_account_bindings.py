"""S3 reconciliation: recurring schedules gain account bindings (§5.5/R4)

Revision ID: 0011_account_bindings
Revises: 0010_transfers
Create Date: 2026-12-21 00:00:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0011_account_bindings'
down_revision: Union[str, None] = '0010_transfers'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Batch mode keeps the column add + index + FK SQLite-compatible.
    # Additive only: deposit reconciliation compares bound inflow rows
    # against the recurring income schedules that land in an account.
    with op.batch_alter_table('recurring_entries', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('account_id', sa.Integer(), nullable=True)
        )
        batch_op.create_index(
            'idx_recurring_account_id', ['account_id'],
            unique=False,
        )
        batch_op.create_foreign_key(
            'fk_recurring_entries_account_id', 'accounts',
            ['account_id'], ['id'],
        )


def downgrade() -> None:
    with op.batch_alter_table('recurring_entries', schema=None) as batch_op:
        batch_op.drop_constraint(
            'fk_recurring_entries_account_id', type_='foreignkey'
        )
        batch_op.drop_index('idx_recurring_account_id')
        batch_op.drop_column('account_id')