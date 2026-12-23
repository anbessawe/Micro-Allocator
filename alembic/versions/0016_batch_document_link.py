"""Batch ↔ document import link: the consolidated history join key (§12.7zh).

Additive-only migration: adds ``import_batches.document_import_id`` (Integer,
nullable, indexed) — the ``document_imports`` audit row a batch was committed
from. Null for the standalone CSV path; set for every batch a document
commit creates, so the Imports history tab can render batches + their
document audit rows in ONE table instead of two stacked cards.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0016_batch_document_link"
down_revision = "0015_account_display_name"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "import_batches",
        sa.Column("document_import_id", sa.Integer(), nullable=True),
    )
    op.create_index(
        "ix_import_batches_document_import_id",
        "import_batches",
        ["document_import_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_import_batches_document_import_id", table_name="import_batches")
    op.drop_column("import_batches", "document_import_id")