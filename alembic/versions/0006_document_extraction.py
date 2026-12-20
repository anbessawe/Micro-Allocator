"""document extraction: tax documents, mortgage statements, import audit

Revision ID: 0006_document_extraction
Revises: 0005_calibration_snapshots
Create Date: 2026-12-19 23:59:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

import api.database  # noqa: F401  (DecimalText column type)


# revision identifiers, used by Alembic.
revision: str = '0006_document_extraction'
down_revision: Union[str, None] = '0005_calibration_snapshots'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _money_column() -> api.database.DecimalText:
    return api.database.DecimalText(precision=18, scale=2)


def upgrade() -> None:
    op.create_table(
        'tax_documents',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('tax_year', sa.Integer(), nullable=False),
        sa.Column('issuer', sa.String(length=120), nullable=False),
        sa.Column('ein', sa.String(length=20), nullable=False),
        sa.Column('state', sa.String(length=40), nullable=False),
        sa.Column('box1_wages', _money_column(), nullable=True),
        sa.Column('box2_federal_withheld', _money_column(), nullable=True),
        sa.Column('box3_ss_wages', _money_column(), nullable=True),
        sa.Column('box4_ss_tax', _money_column(), nullable=True),
        sa.Column('box5_medicare_wages', _money_column(), nullable=True),
        sa.Column('box6_medicare_tax', _money_column(), nullable=True),
        sa.Column('box16_state_wages', _money_column(), nullable=True),
        sa.Column('box17_state_tax', _money_column(), nullable=True),
        sa.Column('form_type', sa.String(length=16), nullable=False),
        sa.Column('source_sha256', sa.String(length=64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'tax_year', 'issuer', name='uq_tax_documents_year_issuer'
        ),
    )
    op.create_table(
        'mortgage_statements',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('lender', sa.String(length=120), nullable=False),
        sa.Column('loan_number', sa.String(length=60), nullable=False),
        sa.Column('statement_date', sa.Date(), nullable=True),
        sa.Column('due_day', sa.Integer(), nullable=True),
        sa.Column('total_payment', _money_column(), nullable=True),
        sa.Column('principal', _money_column(), nullable=True),
        sa.Column('interest', _money_column(), nullable=True),
        sa.Column('escrow', _money_column(), nullable=True),
        sa.Column('remaining_balance', _money_column(), nullable=True),
        sa.Column(
            'interest_rate_percent',
            api.database.DecimalText(precision=9, scale=4),
            nullable=True,
        ),
        sa.Column('source_sha256', sa.String(length=64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_table(
        'document_imports',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('filename', sa.String(length=200), nullable=False),
        sa.Column('source_sha256', sa.String(length=64), nullable=False),
        sa.Column('kind', sa.String(length=24), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('warnings', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_document_imports_source_sha256',
        'document_imports',
        ['source_sha256'],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        'ix_document_imports_source_sha256', table_name='document_imports'
    )
    op.drop_table('document_imports')
    op.drop_table('mortgage_statements')
    op.drop_table('tax_documents')