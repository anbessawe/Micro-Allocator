"""bank import support: merchant rules and transaction import hashes

Revision ID: 0003_bank_imports
Revises: 0002_named_scenarios
Create Date: 2026-12-19 15:00:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0003_bank_imports'
down_revision: Union[str, None] = '0002_named_scenarios'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'merchant_rules',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('pattern', sa.String(length=120), nullable=False),
        sa.Column('category', sa.String(length=80), nullable=False),
        sa.Column('priority', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('pattern', name='uq_merchant_rules_pattern'),
    )
    op.create_index(
        'idx_merchant_rules_category',
        'merchant_rules',
        ['category'],
        unique=False,
    )
    op.add_column(
        'transactions',
        sa.Column('import_hash', sa.String(length=64), nullable=True),
    )
    op.create_index(
        'ix_transactions_import_hash',
        'transactions',
        ['import_hash'],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index('ix_transactions_import_hash', table_name='transactions')
    op.drop_column('transactions', 'import_hash')
    op.drop_index('idx_merchant_rules_category', table_name='merchant_rules')
    op.drop_table('merchant_rules')
