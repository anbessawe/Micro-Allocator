"""S4: income sources + allocations (``architecturalnotes.md`` §5.1/D4/D12).

Additive-only migration:

- ``income_sources`` — the R1/R2 "source" axis (where income came from:
  employer, client, person). ``kind`` distinguishes W-2 employers
  (``w2_employer``, the D5 gross-baseline carriers) from personal
  deposits and anything else.
- ``income_allocations`` — the R1 "allocation" axis: one row per
  (transaction, allocation) with its amount, so one paycheck can split
  into 401k + healthcare + deferred comp + garnishment + taxes + the
  net deposit. The allocation *names* live in the ``kv_state``
  ``income_allocations`` vocabulary (same KVState pattern as
  ``bank_category_aliases``), so renaming the vocabulary needs no
  migration.
- Seed vocabulary: the D12 agreed defaults (401k, Healthcare, Deferred
  Comp, Garnishment, Taxes) — D12 holds the schema and an empty default
  vocabulary now; the W-2/garnishment data arrives later (S6).

Money stays Decimal TEXT (``MoneyColumn``), per the financial-ledger
rule.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

import api.database  # noqa: F401  (DecimalText column type)

revision = "0012_income_sources"
down_revision = "0011_account_bindings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "income_sources",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False
        ),
    )
    op.create_index("uq_income_sources_name", "income_sources", ["name"], unique=True)

    op.create_table(
        "income_allocations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "transaction_id",
            sa.Integer(),
            sa.ForeignKey("transactions.id"),
            nullable=False,
        ),
        sa.Column("allocation", sa.String(length=80), nullable=False),
        sa.Column(
            "amount",
            api.database.DecimalText(precision=18, scale=2),
            nullable=False,
        ),
    )
    op.create_index(
        "idx_income_allocations_transaction_id",
        "income_allocations",
        ["transaction_id"],
    )
    op.create_index(
        "idx_income_allocations_allocation",
        "income_allocations",
        ["allocation"],
    )

    # D12: seed the allocation vocabulary into ``kv_state`` (the names are
    # editable at runtime; this is only the default set).
    conn = op.get_bind()
    existing = conn.execute(
        sa.text("SELECT value FROM kv_state WHERE key = :key"),
        {"key": "income_allocations"},
    ).fetchone()
    if existing is None:
        conn.execute(
            sa.text("INSERT INTO kv_state (key, value) VALUES (:key, :value)"),
            {
                "key": "income_allocations",
                "value": '["401k", "Healthcare", "Deferred Comp", "Garnishment", "Taxes"]',
            },
        )

    # The source link on transactions (additive column; existing rows
    # stay valid with source_id NULL → Unassigned).
    with op.batch_alter_table("transactions") as batch_op:
        batch_op.add_column(
            sa.Column("source_id", sa.Integer(), nullable=True)
        )
        batch_op.create_index("ix_transactions_source_id", ["source_id"])
        batch_op.create_foreign_key(
            "fk_transactions_source_id", "income_sources", ["source_id"], ["id"]
        )


def downgrade() -> None:
    with op.batch_alter_table("transactions") as batch_op:
        batch_op.drop_constraint("fk_transactions_source_id", type_="foreignkey")
        batch_op.drop_index("ix_transactions_source_id")
        batch_op.drop_column("source_id")
    op.drop_index("idx_income_allocations_allocation", table_name="income_allocations")
    op.drop_index(
        "idx_income_allocations_transaction_id", table_name="income_allocations"
    )
    op.drop_table("income_allocations")
    op.drop_index("uq_income_sources_name", table_name="income_sources")
    op.drop_table("income_sources")
    conn = op.get_bind()
    conn.execute(
        sa.text("DELETE FROM kv_state WHERE key = :key"),
        {"key": "income_allocations"},
    )