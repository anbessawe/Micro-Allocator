"""§12.7zo: the three main-category buckets + the import-time transaction tag.

Additive-only migration:

- ``financial_categories.bucket`` — the category's main bucket
  (``deposit`` / ``payment`` / ``loan``), nullable=False with server
  default ``"payment"`` so every pre-existing row lands on the payment
  bucket (the catchall); the seed re-writes the seeded names' buckets
  idempotently. The bucket sits BESIDE the sign classes
  (``is_income``/``is_transfer``/``sign_agnostic`` keep the sign
  validation) — it groups the vocabulary by relatedness so imports and
  reports can file rows by account world.
- ``transactions.bucket`` — nullable indexed tag written at import time
  from the bound account's kind (debit/savings/employer/investment →
  deposit, checking/credit → payment, mortgage → loan) with the
  category's bucket as the unbound fallback. NULL for manual entries and
  legacy rows.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0017_category_buckets"
down_revision = "0016_batch_document_link"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "financial_categories",
        sa.Column(
            "bucket",
            sa.String(length=16),
            nullable=False,
            server_default="payment",
        ),
    )
    op.add_column(
        "transactions",
        sa.Column("bucket", sa.String(length=16), nullable=True),
    )
    op.create_index("idx_transactions_bucket", "transactions", ["bucket"])


def downgrade() -> None:
    op.drop_index("idx_transactions_bucket", table_name="transactions")
    op.drop_column("transactions", "bucket")
    op.drop_column("financial_categories", "bucket")