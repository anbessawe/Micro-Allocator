"""tax documents: unique constraint on (tax_year, issuer, form_type)

Revision ID: 0007_tax_documents_form_type
Revises: 0006_document_extraction
Create Date: 2026-12-20 00:00:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import api.database  # noqa: F401  (DecimalText column type)


# revision identifiers, used by Alembic.
revision: str = '0007_tax_documents_form_type'
down_revision: Union[str, None] = '0006_document_extraction'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Batch mode keeps this SQLite-compatible: SQLite cannot drop a named
    # table constraint without recreating the table, so Alembic rebuilds the
    # table for the constraint swap.
    with op.batch_alter_table('tax_documents', schema=None) as batch_op:
        batch_op.drop_constraint('uq_tax_documents_year_issuer', type_='unique')
        batch_op.create_unique_constraint(
            'uq_tax_documents_year_issuer_form',
            ['tax_year', 'issuer', 'form_type'],
        )


def downgrade() -> None:
    with op.batch_alter_table('tax_documents', schema=None) as batch_op:
        batch_op.drop_constraint('uq_tax_documents_year_issuer_form', type_='unique')
        batch_op.create_unique_constraint(
            'uq_tax_documents_year_issuer', ['tax_year', 'issuer']
        )