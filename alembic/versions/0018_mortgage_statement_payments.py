"""§slice A: the mortgage statement payment-history children.

Additive-only migration: creates ``mortgage_statement_payments`` — one row
per past payment of a mortgage statement's Payment History / Transaction
Ledger section (the ``MortgageFields.payment_history`` home) — and adds
``mortgage_statements.updated_at`` (the fingerprint-upsert's last-update
timestamp). The FK to ``mortgage_statements`` cascades on delete (the
statement row takes its history with it); ``statement_id`` is indexed (the
parent upsert replaces the children by statement). Plain create_table +
add_column — no batch_alter_table or server_default needed (no existing
column changes type; the new column is nullable).
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import api.database  # noqa: F401  (DecimalText column type)


# revision identifiers, used by Alembic.
revision: str = '0018_mortgage_statement_payments'
down_revision: Union[str, None] = '0017_category_buckets'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _money_column() -> api.database.DecimalText:
    return api.database.DecimalText(precision=18, scale=2)


def upgrade() -> None:
    op.create_table(
        'mortgage_statement_payments',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            'statement_id',
            sa.Integer(),
            sa.ForeignKey('mortgage_statements.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column('payment_date', sa.Date(), nullable=True),
        sa.Column('principal_and_interest', _money_column(), nullable=True),
        sa.Column('escrow', _money_column(), nullable=True),
        sa.Column('total', _money_column(), nullable=True),
        sa.Column('ytd_interest', _money_column(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_mortgage_statement_payments_statement_id',
        'mortgage_statement_payments',
        ['statement_id'],
        unique=False,
    )
    # §slice A: the fingerprint upsert records its last update here
    # (nullable — null until a re-commit updates the row).
    op.add_column(
        'mortgage_statements',
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('mortgage_statements', 'updated_at')
    op.drop_index(
        'ix_mortgage_statement_payments_statement_id',
        table_name='mortgage_statement_payments',
    )
    op.drop_table('mortgage_statement_payments')