"""income_allocations.amount → NUMERIC(18,2) — the declared money contract.

Revision ID: 0025_money_column_type
Revises: 0024_fk_cascades
Create Date: 2026-12-29 12:00:00.000000

"""

from __future__ import annotations

from typing import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0025_money_column_type'
down_revision: str | None = '0024_fk_cascades'
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    """§12.7zzz13: align the column with the ORM's declared type.

    ``MoneyColumn`` (``DecimalText(18, 2)``) declares NUMERIC(18,2) on
    PostgreSQL, but ``income_allocations.amount`` was a VARCHAR(96) — the
    0024 FK rebuild hardcoded the pre-Alembic shape. Every OTHER money
    column is NUMERIC in prod; this one alone diverged, so the first
    SELECT over the table died: the ORM builds a NUMERIC result processor
    (the declared type) that meets the cursor's VARCHAR OID 1043 and
    raises "Unknown PG numeric type: 1043". The revert path
    (``revert_import_batch`` → ``delete_allocations_for_transaction``)
    hit it on the clean-app run.

    SQLite needs no change: its declared shape is ``String(96)`` and
    ``test_schema_parity``'s DDL contract holds. The ALTER is
    data-preserving (the table is empty in prod today; any stored rows
    are numeric strings, which the cast accepts).
    """
    conn = op.get_bind()
    if conn.dialect.name != "postgresql":
        return
    conn.execute(
        sa.text(
            "ALTER TABLE income_allocations "
            "ALTER COLUMN amount TYPE NUMERIC(18, 2) USING amount::numeric"
        )
    )


def downgrade() -> None:
    """Back to the 0024-era shape (the pre-Alembic VARCHAR(96))."""
    conn = op.get_bind()
    if conn.dialect.name != "postgresql":
        return
    conn.execute(
        sa.text(
            "ALTER TABLE income_allocations "
            "ALTER COLUMN amount TYPE VARCHAR(96) USING amount::text"
        )
    )
