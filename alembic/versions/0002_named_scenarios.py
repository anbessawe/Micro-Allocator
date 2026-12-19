"""named scenarios

Revision ID: 0002_named_scenarios
Revises: 0001_baseline
Create Date: 2026-12-19 10:00:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0002_named_scenarios'
down_revision: Union[str, None] = '0001_baseline'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'named_scenarios',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('section', sa.String(length=32), nullable=False),
        sa.Column('name', sa.String(length=80), nullable=False),
        sa.Column('payload', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'section', 'name', name='uq_named_scenarios_section_name'
        ),
    )
    op.create_index(
        'idx_named_scenarios_section',
        'named_scenarios',
        ['section'],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index('idx_named_scenarios_section', table_name='named_scenarios')
    op.drop_table('named_scenarios')
