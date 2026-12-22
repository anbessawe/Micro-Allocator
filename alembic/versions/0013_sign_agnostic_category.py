"""§12.7c: the ``sign_agnostic`` category flag (refunds sink).

Additive-only migration: adds ``financial_categories.sign_agnostic``
(nullable=False, default False). A sign-agnostic category accepts EITHER
row sign (the seeded ``Refund`` category absorbs sign-mismatched bank
labels — e.g. ``Airfare`` expenses on an income-signed export) while
still counting as a payment in the reports, unlike ``is_transfer``
(transfers leave both buckets). Money stays Decimal TEXT per the
financial-ledger rule.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0013_sign_agnostic_category"
down_revision = "0012_income_sources"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "financial_categories",
        sa.Column(
            "sign_agnostic",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    op.drop_column("financial_categories", "sign_agnostic")