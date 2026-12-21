"""accounts backbone: the accounts table + transactions.account_id (S1)

Revision ID: 0009_accounts
Revises: 0008_import_batches
Create Date: 2026-12-21 00:00:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import api.database  # noqa: F401  (DecimalText column type)


# revision identifiers, used by Alembic.
revision: str = '0009_accounts'
down_revision: Union[str, None] = '0008_import_batches'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'accounts',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('institution', sa.String(length=120), nullable=False),
        sa.Column('kind', sa.String(length=24), nullable=False,
                  server_default='other'),
        sa.Column('account_number', sa.String(length=40), nullable=False,
                  server_default=''),
        sa.Column('label', sa.String(length=120), nullable=False),
        sa.Column('is_asset', sa.Boolean(), nullable=False,
                  server_default=sa.true()),
        sa.Column(
            'interest_rate_percent',
            api.database.DecimalText(precision=9, scale=4),
            nullable=True,
        ),
        sa.Column('lender', sa.String(length=120), nullable=False,
                  server_default=''),
        sa.Column('loan_number', sa.String(length=60), nullable=False,
                  server_default=''),
        sa.Column('notes', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_accounts_kind', 'accounts', ['kind'], unique=False)
    # Batch mode keeps the column add + index + FK SQLite-compatible.
    with op.batch_alter_table('transactions', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('account_id', sa.Integer(), nullable=True)
        )
        batch_op.create_index(
            'ix_transactions_account_id', ['account_id'], unique=False
        )
        batch_op.create_foreign_key(
            'fk_transactions_account_id', 'accounts', ['account_id'], ['id']
        )


def downgrade() -> None:
    with op.batch_alter_table('transactions', schema=None) as batch_op:
        batch_op.drop_constraint(
            'fk_transactions_account_id', type_='foreignkey'
        )
        batch_op.drop_index('ix_transactions_account_id')
        batch_op.drop_column('account_id')
    op.drop_index('idx_accounts_kind', table_name='accounts')
    op.drop_table('accounts')