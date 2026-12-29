"""§12.7zzz10: the FK cascades — the three missing ON DELETE behaviors.

The optimization audit (note.md §12.7zxt candidate 5): three FKs lacked
an ``ON DELETE`` behavior, so the services deleted children BY HAND
(the ``income_allocations`` hand-delete in ``tracker.delete_transaction``
+ ``process_csv.revert_import_batch``). The hand-deletes stay (they are
the explicit contract the pins carry), but the FKs now enforce the
contract at the database level too — a hand-written ``DELETE`` from any
path (the reset script, a future migration, a raw-SQL fix) can never
leave a child orphaned:

- ``income_allocations.transaction_id`` → ``ON DELETE CASCADE`` (an
  allocation dies with its transaction — the S4/R1 rule).
- ``transactions.import_batch_id`` → ``ON DELETE SET NULL`` (the batch
  dies; its rows survive UNBOUND — the revert contract).
- ``transactions.transfer_pair_id`` → ``ON DELETE SET NULL`` (the pair
  row dies; its legs survive as standalone transfer rows — the
  ``delete_transfer`` contract).

SQLite batch mode: the ``income_allocations`` FK was created INLINE in
0012 (no constraint name), so ``drop_constraint`` has nothing to drop —
the rewrite copies the table into a named-constraint shape (the
``fk_income_allocations_transaction_id`` name this migration gives it).
The two transactions FKs were NAMED by their migrations (0008 / 0010),
so they ride the plain ``drop_constraint`` + ``create_foreign_key``
recipe (0009_accounts pattern). Data-preserving: no row moves.
"""

from __future__ import annotations

from typing import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0024_fk_cascades'
down_revision: str | None = '0023_settings_kv_merge'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _rebuild_income_allocations(cascade: bool) -> None:
    """Rebuild ``income_allocations`` with the NAMED transaction FK.

    The 0012 inline FK carries no name, so batch mode cannot drop it by
    name — the table is copied into the named-constraint shape instead
    (the same copy-and-swap recipe SQLite batch mode runs internally).
    ``cascade`` picks the ON DELETE behavior (True = CASCADE, the slice
    contract; False = the baseline's NO ACTION, the downgrade).

    Skips when the table is absent: the 0023 fixture builds a HAND-MADE
    0022-era schema (kv_state + app_settings + alembic_version only), so
    the copy has nothing to copy. The existence probe is dialect-aware
    (``sqlite_master`` on SQLite, ``information_schema`` on PostgreSQL —
    prod runs Postgres).
    """
    conn = op.get_bind()
    dialect = conn.dialect.name
    if dialect == "sqlite":
        probe = (
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='income_allocations'"
        )
    else:
        probe = (
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_name = 'income_allocations'"
        )
    if conn.execute(sa.text(probe)).fetchone() is None:
        return
    on_delete = "ON DELETE CASCADE" if cascade else ""
    # The PRAGMA toggles are SQLite-only (they relax FK checking across
    # the drop/recreate); Postgres has no such toggle — its DROP TABLE
    # doesn't need one.
    if dialect == "sqlite":
        conn.execute(sa.text("PRAGMA foreign_keys=OFF"))
    conn.execute(
        sa.text(
            f"""
            CREATE TABLE income_allocations_new (
                id INTEGER NOT NULL,
                transaction_id INTEGER NOT NULL,
                allocation VARCHAR(80) NOT NULL,
                amount VARCHAR(96) NOT NULL,
                PRIMARY KEY (id),
                CONSTRAINT fk_income_allocations_transaction_id
                    FOREIGN KEY(transaction_id) REFERENCES transactions (id)
                    {on_delete}
            )
            """
        )
    )
    conn.execute(
        sa.text(
            "INSERT INTO income_allocations_new SELECT * FROM income_allocations"
        )
    )
    conn.execute(
        sa.text("DROP TABLE income_allocations")
    )
    conn.execute(
        sa.text("ALTER TABLE income_allocations_new RENAME TO income_allocations")
    )
    # The raw rebuild drops the table's indexes — re-create the two the
    # ORM declares (0012's ``idx_income_allocations_*``).
    conn.execute(
        sa.text(
            "CREATE INDEX idx_income_allocations_transaction_id "
            "ON income_allocations (transaction_id)"
        )
    )
    conn.execute(
        sa.text(
            "CREATE INDEX idx_income_allocations_allocation "
            "ON income_allocations (allocation)"
        )
    )
    if dialect == "sqlite":
        conn.execute(sa.text("PRAGMA foreign_keys=ON"))


def upgrade() -> None:
    # --- 1. income_allocations.transaction_id → CASCADE --------------------
    _rebuild_income_allocations(cascade=True)

    # --- 2. transactions.import_batch_id → SET NULL -------------------------
    with op.batch_alter_table('transactions', schema=None) as batch_op:
        batch_op.drop_constraint(
            'fk_transactions_import_batch_id', type_='foreignkey'
        )
        batch_op.create_foreign_key(
            'fk_transactions_import_batch_id',
            'import_batches',
            ['import_batch_id'],
            ['id'],
            ondelete='SET NULL',
        )

    # --- 3. transactions.transfer_pair_id → SET NULL ------------------------
    with op.batch_alter_table('transactions', schema=None) as batch_op:
        batch_op.drop_constraint(
            'fk_transactions_transfer_pair_id', type_='foreignkey'
        )
        batch_op.create_foreign_key(
            'fk_transactions_transfer_pair_id',
            'transfers',
            ['transfer_pair_id'],
            ['id'],
            ondelete='SET NULL',
        )


def downgrade() -> None:
    # The baseline-era constraints carried no ON DELETE behavior.
    _rebuild_income_allocations(cascade=False)
    with op.batch_alter_table('transactions', schema=None) as batch_op:
        batch_op.drop_constraint(
            'fk_transactions_import_batch_id', type_='foreignkey'
        )
        batch_op.create_foreign_key(
            'fk_transactions_import_batch_id',
            'import_batches',
            ['import_batch_id'],
            ['id'],
        )
        batch_op.drop_constraint(
            'fk_transactions_transfer_pair_id', type_='foreignkey'
        )
        batch_op.create_foreign_key(
            'fk_transactions_transfer_pair_id',
            'transfers',
            ['transfer_pair_id'],
            ['id'],
        )
