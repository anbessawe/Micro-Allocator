"""§12.7zvv: the financial-institution tier + the transaction audit column.

The user's 2026-12-27 restructure: the institution tier (BOA / NFCU /
Capital One — what the user thinks of as "an account") becomes a
first-class entity, and the account tier (the individual checking/
savings/card rows) hangs under it. A card lost and reissued is a NEW
account row under the SAME institution, so the institution never
duplicates while the number updates.

- NEW ``financial_institutions`` — one row per canonical institution
  name (``canonical_name`` unique).
- NEW ``financial_institution_aliases`` — the name variants ("NFCU" /
  "Navy Federal Credit Union") folded onto ONE entity (``name`` unique
  globally so two institutions never claim the same variant).
- ``accounts.financial_institution_id`` — the FK replacing the free-text
  institution identity (the ``institution`` column STAYS as the
  denormalized display cache; the FK is the source of truth).
- ``transactions.financial_institution_id`` — the stamped FK on every
  imported row (the grid's Financial-institution column).
- ``transactions.updated_at`` — the last-edit timestamp (the grid's
  Audit column — "Imported … · edited …").

Backfill (deterministic): one institution entity per distinct trimmed
``accounts.institution`` string; every account row's FK points at its
string's entity; every BOUND transaction's FK copies its bound account's
institution. Rows stay unbound/unstamped until an import binds them.
"""

from __future__ import annotations

from typing import Sequence

from alembic import op
import sqlalchemy as sa

import api.database  # noqa: F401  (DecimalText column type)


# revision identifiers, used by Alembic.
revision: str = '0021_financial_institutions'
down_revision: str | None = '0020_statement_loan_type'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- 1. the institution entity + its alias families -------------------
    op.create_table(
        'financial_institutions',
        sa.Column(
            'id', sa.Integer(), autoincrement=True, primary_key=True
        ),
        sa.Column('canonical_name', sa.String(120), nullable=False),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text('CURRENT_TIMESTAMP'),
        ),
        sa.UniqueConstraint('canonical_name', name='uq_financial_institutions_name'),
    )
    op.create_table(
        'financial_institution_aliases',
        sa.Column(
            'id', sa.Integer(), autoincrement=True, primary_key=True
        ),
        sa.Column('name', sa.String(120), nullable=False),
        sa.Column(
            'financial_institution_id',
            sa.Integer(),
            sa.ForeignKey('financial_institutions.id'),
            nullable=False,
        ),
        sa.Column(
            'created_at',
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text('CURRENT_TIMESTAMP'),
        ),
        sa.UniqueConstraint('name', name='uq_financial_institution_aliases_name'),
    )
    op.create_index(
        'ix_financial_institution_aliases_financial_institution_id',
        'financial_institution_aliases',
        ['financial_institution_id'],
    )

    # --- 2. the transaction columns ---------------------------------------
    # (SQLite cannot ALTER a constraint in place — the FK rides batch
    # mode's named create_foreign_key, the 0009_accounts pattern.)
    with op.batch_alter_table('transactions', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('financial_institution_id', sa.Integer(), nullable=True)
        )
        batch_op.add_column(
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True)
        )
        batch_op.create_index(
            'ix_transactions_financial_institution_id',
            ['financial_institution_id'],
            unique=False,
        )
        batch_op.create_foreign_key(
            'fk_transactions_financial_institution_id',
            'financial_institutions',
            ['financial_institution_id'],
            ['id'],
        )

    # --- 3. the account FK (additive — the institution string column stays) --
    with op.batch_alter_table('accounts', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('financial_institution_id', sa.Integer(), nullable=True)
        )
        batch_op.create_index(
            'ix_accounts_financial_institution_id',
            ['financial_institution_id'],
            unique=False,
        )
        batch_op.create_foreign_key(
            'fk_accounts_financial_institution_id',
            'financial_institutions',
            ['financial_institution_id'],
            ['id'],
        )

    # --- 4. the deterministic backfill ------------------------------------
    conn = op.get_bind()
    # One entity per distinct trimmed institution string.
    conn.execute(
        sa.text(
            """
            INSERT INTO financial_institutions (canonical_name)
            SELECT DISTINCT TRIM(institution)
            FROM accounts
            WHERE TRIM(institution) <> ''
            """
        )
    )
    # Every account row points at its string's entity.
    conn.execute(
        sa.text(
            """
            UPDATE accounts
            SET financial_institution_id = (
                SELECT id FROM financial_institutions
                WHERE canonical_name = TRIM(accounts.institution)
            )
            """
        )
    )
    # Every bound transaction copies its bound account's institution.
    conn.execute(
        sa.text(
            """
            UPDATE transactions
            SET financial_institution_id = (
                SELECT a.financial_institution_id FROM accounts a
                WHERE a.id = transactions.account_id
            )
            WHERE account_id IS NOT NULL
            """
        )
    )


def downgrade() -> None:
    with op.batch_alter_table('accounts', schema=None) as batch_op:
        batch_op.drop_constraint(
            'fk_accounts_financial_institution_id', type_='foreignkey'
        )
        batch_op.drop_index('ix_accounts_financial_institution_id')
        batch_op.drop_column('financial_institution_id')
    with op.batch_alter_table('transactions', schema=None) as batch_op:
        batch_op.drop_constraint(
            'fk_transactions_financial_institution_id', type_='foreignkey'
        )
        batch_op.drop_index('ix_transactions_financial_institution_id')
        batch_op.drop_column('updated_at')
        batch_op.drop_column('financial_institution_id')
    op.drop_index(
        'ix_financial_institution_aliases_financial_institution_id',
        table_name='financial_institution_aliases',
    )
    op.drop_table('financial_institution_aliases')
    op.drop_table('financial_institutions')
