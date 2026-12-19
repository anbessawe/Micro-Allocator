"""recurring schedule cadence

Revision ID: 0004_schedule_cadence
Revises: 0003_bank_imports
Create Date: 2026-12-19 16:00:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0004_schedule_cadence'
down_revision: Union[str, None] = '0003_bank_imports'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'recurring_entries',
        sa.Column(
            'cadence',
            sa.String(length=16),
            nullable=False,
            server_default='monthly',
        ),
    )


def downgrade() -> None:
    op.drop_column('recurring_entries', 'cadence')