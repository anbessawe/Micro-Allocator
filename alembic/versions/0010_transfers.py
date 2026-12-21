"""S2 transfers: transfers table + transaction pair columns (§5.1/D2)

Revision ID: 0010_transfers
Revises: 0009_accounts
Create Date: 2026-12-21 00:00:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import api.database  # noqa: F401  (DecimalText column type)


# revision identifiers, used by Alembic.
revision: str = '0010_transfers'
down_revision: Union[str, None] = '0009_accounts'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'transfers',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('from_account_id', sa.Integer(), nullable=True),
        sa.Column('to_account_id', sa.Integer(), nullable=True),
        sa.Column(
            'amount',
            api.database.DecimalText(precision=18, scale=2),
            nullable=False,
        ),
        sa.Column('transfer_date', sa.DateTime(timezone=True), nullable=False),
        sa.Column('note', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(
            ['from_account_id'], ['accounts.id'],
            name='fk_transfers_from_account_id',
        ),
        sa.ForeignKeyConstraint(
            ['to_account_id'], ['accounts.id'],
            name='fk_transfers_to_account_id',
        ),
    )
    op.create_index(
        'ix_transfers_from_account_id', 'transfers', ['from_account_id'],
        unique=False,
    )
    op.create_index(
        'ix_transfers_to_account_id', 'transfers', ['to_account_id'],
        unique=False,
    )
    op.create_index(
        'ix_transfers_transfer_date', 'transfers', ['transfer_date'],
        unique=False,
    )
    # Batch mode keeps the column add + index + FK SQLite-compatible.
    with op.batch_alter_table('transactions', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('transfer_pair_id', sa.Integer(), nullable=True)
        )
        batch_op.add_column(
            sa.Column('direction', sa.String(length=16), nullable=True)
        )
        batch_op.create_index(
            'ix_transactions_transfer_pair_id', ['transfer_pair_id'],
            unique=False,
        )
        batch_op.create_foreign_key(
            'fk_transactions_transfer_pair_id', 'transfers',
            ['transfer_pair_id'], ['id'],
        )
    # Third sign class (§5.1): a transfer category accepts either sign and
    # is excluded from the income/payment reports. Additive only.
    with op.batch_alter_table('financial_categories', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('is_transfer', sa.Boolean(), nullable=False,
                      server_default=sa.false())
        )


def downgrade() -> None:
    with op.batch_alter_table('financial_categories', schema=None) as batch_op:
        batch_op.drop_column('is_transfer')
    with op.batch_alter_table('transactions', schema=None) as batch_op:
        batch_op.drop_constraint(
            'fk_transactions_transfer_pair_id', type_='foreignkey'
        )
        batch_op.drop_index('ix_transactions_transfer_pair_id')
        batch_op.drop_column('direction')
        batch_op.drop_column('transfer_pair_id')
    op.drop_index('ix_transfers_transfer_date', table_name='transfers')
    op.drop_index('ix_transfers_to_account_id', table_name='transfers')
    op.drop_index('ix_transfers_from_account_id', table_name='transfers')
    op.drop_table('transfers')