"""Account display names: the user's chosen name for an account.

Additive-only migration: adds ``accounts.display_name`` (String(120),
not-null, default ""). The name is the TOP display precedence on every
account surface — transfer ledger rows, the cash view, settings — so a
money move reads "Capital One → Navy Federal" instead of an account
number. "" means unset: the label (then institution + number) shows.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0015_account_display_name"
down_revision = "0014_account_balances"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "accounts",
        sa.Column(
            "display_name",
            sa.String(length=120),
            nullable=False,
            server_default="",
        ),
    )


def downgrade() -> None:
    op.drop_column("accounts", "display_name")