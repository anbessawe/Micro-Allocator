"""import batches: group committed imports so they can be listed and reverted

Revision ID: 0008_import_batches
Revises: 0007_tax_documents_form_type
Create Date: 2026-12-20 00:00:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import api.database  # noqa: F401  (DecimalText column type)


# revision identifiers, used by Alembic.
revision: str = '0008_import_batches'
down_revision: Union[str, None] = '0007_tax_documents_form_type'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'import_batches',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('source_kind', sa.String(length=24), nullable=False,
                  server_default='csv'),
        sa.Column('filename', sa.String(length=200), nullable=False,
                  server_default=''),
        sa.Column('account', sa.String(length=80), nullable=False,
                  server_default=''),
        sa.Column('source_label', sa.String(length=40), nullable=False,
                  server_default='CSV Import'),
        sa.Column('transaction_count', sa.Integer(), nullable=False,
                  server_default='0'),
        sa.Column('reverted_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    # Batch mode keeps the column add + index SQLite-compatible.
    with op.batch_alter_table('transactions', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('import_batch_id', sa.Integer(), nullable=True)
        )
        batch_op.create_index(
            'ix_transactions_import_batch_id', ['import_batch_id'],
            unique=False,
        )
        batch_op.create_foreign_key(
            'fk_transactions_import_batch_id',
            'import_batches',
            ['import_batch_id'],
            ['id'],
        )


def downgrade() -> None:
    with op.batch_alter_table('transactions', schema=None) as batch_op:
        batch_op.drop_constraint(
            'fk_transactions_import_batch_id', type_='foreignkey'
        )
        batch_op.drop_index('ix_transactions_import_batch_id')
        batch_op.drop_column('import_batch_id')
    op.drop_table('import_batches')