"""§12.7zpq (slice B): the loan family tag on mortgage statements.

Adds ``mortgage_statements.loan_type`` — the loan family the statement
belongs to (``mortgage``/``auto``/``student``/``card``). NOT NULL with a
``server_default`` of ``mortgage``: the pre-slice rows read as mortgages
(the table's original contract) until a re-commit records the extracted
family; SQLite can't drop a column default, so the default rides the
column (the repo's standing rule for added not-null columns).
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import api.database  # noqa: F401  (DecimalText column type)


# revision identifiers, used by Alembic.
revision: str = '0020_statement_loan_type'
down_revision: Union[str, None] = '0019_mortgage_ytd_activity'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'mortgage_statements',
        sa.Column(
            'loan_type',
            sa.String(20),
            nullable=False,
            server_default='mortgage',
        ),
    )


def downgrade() -> None:
    with op.batch_alter_table('mortgage_statements') as batch:
        batch.drop_column('loan_type')