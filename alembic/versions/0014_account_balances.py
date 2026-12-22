"""§12.7l slice A: per-account balances (statement-derived + manual).

Additive-only migration: adds ``accounts.balance`` (nullable Decimal TEXT,
the financial-ledger rule — never float) and ``accounts.balance_as_of``
(nullable DATE, the date the balance belongs to). A bank-statement commit
stores the statement's last ``running_balance`` per bound account; the
Banking settings also allow a manual entry (latest wins). The cash-view
endpoint sums the asset accounts' balances.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

import api.database  # noqa: F401  (DecimalText column type)

revision = "0014_account_balances"
down_revision = "0013_sign_agnostic_category"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "accounts",
        sa.Column(
            "balance", api.database.DecimalText(precision=18, scale=2), nullable=True
        ),
    )
    op.add_column(
        "accounts",
        sa.Column("balance_as_of", sa.Date(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("accounts", "balance_as_of")
    op.drop_column("accounts", "balance")