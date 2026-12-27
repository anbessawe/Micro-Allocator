"""§12.7zxn: the YTD breakdown columns + the maturity date + the activity lines.

Additive-only migration: adds the three "Paid Year to Date" money columns
(``ytd_principal`` / ``ytd_escrow`` / ``ytd_total``) to
``mortgage_statement_payments`` (the breakdown's YTD column the extraction
used to drop), ``mortgage_statements.maturity_date`` (the Account
Information section's Maturity Date line), and creates
``mortgage_statement_activities`` — one row per Transaction Activity line
(Date / Description / Charges / Payments) with a cascading FK to
``mortgage_statements`` (the parent upsert replaces the lines on every
re-commit). Plain create_table + add_column — no batch_alter_table needed
(every new column is nullable).
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import api.database  # noqa: F401  (DecimalText column type)


# revision identifiers, used by Alembic.
revision: str = '0019_mortgage_ytd_activity'
down_revision: Union[str, None] = '0018_mortgage_statement_payments'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _money_column() -> api.database.DecimalText:
    return api.database.DecimalText(precision=18, scale=2)


def upgrade() -> None:
    # §12.7zxn: the "Paid Year to Date" breakdown figures.
    op.add_column(
        'mortgage_statement_payments',
        sa.Column('ytd_principal', _money_column(), nullable=True),
    )
    op.add_column(
        'mortgage_statement_payments',
        sa.Column('ytd_escrow', _money_column(), nullable=True),
    )
    op.add_column(
        'mortgage_statement_payments',
        sa.Column('ytd_total', _money_column(), nullable=True),
    )
    # §12.7zxn: the loan's maturity date (Account Information section).
    op.add_column(
        'mortgage_statements',
        sa.Column('maturity_date', sa.Date(), nullable=True),
    )
    # §12.7zxn: the Transaction Activity ledger lines.
    op.create_table(
        'mortgage_statement_activities',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            'statement_id',
            sa.Integer(),
            sa.ForeignKey('mortgage_statements.id', ondelete='CASCADE'),
            nullable=False,
        ),
        sa.Column('activity_date', sa.Date(), nullable=True),
        sa.Column('description', sa.String(length=200), nullable=False),
        sa.Column('charges', _money_column(), nullable=True),
        sa.Column('payments', _money_column(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_mortgage_statement_activities_statement_id',
        'mortgage_statement_activities',
        ['statement_id'],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        'ix_mortgage_statement_activities_statement_id',
        table_name='mortgage_statement_activities',
    )
    op.drop_table('mortgage_statement_activities')
    op.drop_column('mortgage_statements', 'maturity_date')
    op.drop_column('mortgage_statement_payments', 'ytd_total')
    op.drop_column('mortgage_statement_payments', 'ytd_escrow')
    op.drop_column('mortgage_statement_payments', 'ytd_principal')