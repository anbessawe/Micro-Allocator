"""§12.7zvw: the payment-history rows' interest legs get their true names.

The user's 2026-12-27 diagnosis of the breakdown table: the statement
prints FOUR components per column group — Principal / Interest / Escrow /
Total — for BOTH "Paid Last Month" AND "Paid Year to Date", but the
storage only held two of them under misleading names:

- ``principal_and_interest`` ALWAYS held the last-month PRINCIPAL leg
  (605.20 in the user's row), never a P&I sum → RENAMED ``principal``.
- ``ytd_interest`` ALWAYS held the last-month INTEREST leg (386.80 in
  the user's row), never a year-to-date total → RENAMED ``interest``.
- The YTD column's INTEREST figure (4,968.23) had no column at all →
  NEW ``ytd_interest`` (the §12.7zxn slice had added the other three
  YTD columns — principal/escrow/total — but no interest home).

Plain data-preserving renames (``alter_column`` → ``new_column_name``)
plus one nullable add — the same create/add recipe 0018/0019 used, with
SQLite batch mode enabled for the renames (the env's ``render_as_batch``).
No data moves: the columns keep their values under their true names.
"""

from __future__ import annotations

from typing import Sequence

from alembic import op
import sqlalchemy as sa

import api.database


# revision identifiers, used by Alembic.
revision: str = '0022_payment_history_interest_legs'
down_revision: str | None = '0021_financial_institutions'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _money_column() -> api.database.DecimalText:
    return api.database.DecimalText(precision=18, scale=2)


def upgrade() -> None:
    # --- 1. the last-month legs get their true names ----------------------
    op.alter_column(
        'mortgage_statement_payments',
        'principal_and_interest',
        new_column_name='principal',
        existing_type=_money_column(),
        existing_nullable=True,
    )
    op.alter_column(
        'mortgage_statement_payments',
        'ytd_interest',
        new_column_name='interest',
        existing_type=_money_column(),
        existing_nullable=True,
    )
    # --- 2. the YTD column's interest figure gets its home ----------------
    op.add_column(
        'mortgage_statement_payments',
        sa.Column('ytd_interest', _money_column(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('mortgage_statement_payments', 'ytd_interest')
    op.alter_column(
        'mortgage_statement_payments',
        'interest',
        new_column_name='ytd_interest',
        existing_type=_money_column(),
        existing_nullable=True,
    )
    op.alter_column(
        'mortgage_statement_payments',
        'principal',
        new_column_name='principal_and_interest',
        existing_type=_money_column(),
        existing_nullable=True,
    )
