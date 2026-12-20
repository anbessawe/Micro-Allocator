"""forecast-vs-actual calibration snapshots

Revision ID: 0005_calibration_snapshots
Revises: 0004_schedule_cadence
Create Date: 2026-12-19 23:59:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import api.database  # noqa: F401  (DecimalText column type)


# revision identifiers, used by Alembic.
revision: str = '0005_calibration_snapshots'
down_revision: Union[str, None] = '0004_schedule_cadence'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'forecast_snapshots',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('section', sa.String(length=32), nullable=False),
        sa.Column('month', sa.String(length=7), nullable=False),
        sa.Column(
            'projected_value',
            api.database.DecimalText(precision=18, scale=2),
            nullable=False,
        ),
        sa.Column('provenance', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'section', 'month', name='uq_forecast_snapshots_section_month'
        ),
    )
    op.create_index(
        'idx_forecast_snapshots_section',
        'forecast_snapshots',
        ['section'],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index('idx_forecast_snapshots_section', table_name='forecast_snapshots')
    op.drop_table('forecast_snapshots')