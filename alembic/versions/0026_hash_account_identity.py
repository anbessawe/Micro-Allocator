"""§12.7zzz23: the dedupe-hash backfill + the account-label cap widening.

The dedupe fix (``api/pipeline/identity.account_identity_key``) changes the
hash's ACCOUNT component from the label's text to the resolved account's
STABLE identity (``acct:<id>``) — so a label TEXT flip that resolves to the
same account hashes identically and the re-import dedupes. The stored rows
carry the OLD-form hashes (the raw label, ``label.strip().lower()``), so a
re-import after the fix would re-import those rows wholesale. This migration
recomputes every BOUND row's ``import_hash`` in place, to the exact form the
new code produces:

    sha256("acct:<id>|<iso-date>|<amount 2dp>|<collapsed-description>")

The escape-hatch rows (``account_id IS NULL`` — the section-heading labels
the identity chain cannot place) keep their stored hashes: the new fallback
keys the collapsed label, and no stored label carries an internal whitespace
run (verified: ``account ~ '  '`` is empty), so the old
``label.strip().lower()`` and the new collapsed form agree byte-for-byte.

Money stays NUMERIC(18,2); the SQL ``to_char`` mirror of the Python
``format(amount.quantize(CENT, ROUND_HALF_UP), "f")`` is byte-identical for
positive AND negative amounts (verified against the live rows), and
``date AT TIME ZONE 'UTC'`` reproduces the row's ``day.isoformat()``.

The SECOND half widens ``import_batches.account`` from String(80) to
String(120) — the account-label cap the import request schemas carry. A
combined multi-account statement's label can legitimately run past 80
("Michael Damte Yilma — EveryDay Checking - 7077096985 / Membership Savings
- 3097190072" is 86 chars), and the commit stamps that label on the batch;
the old cap 422'd the suggest call and would truncate the batch row. The
schema fields (ImportPreviewRequest/ImportCommitRequest/ImportProcessRequest/
AiCategorySuggestionRequest) moved to 120 in the same slice, matching
``Account.label``'s 120.
"""

from __future__ import annotations

from typing import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0026_hash_account_identity'
down_revision: str | None = '0025_money_column_type'
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    """Recompute the bound rows' hashes + widen the batch account column."""
    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        conn.execute(
            sa.text(
                """
                UPDATE transactions AS t
                SET import_hash = encode(
                    sha256(
                        ('acct:' || t.account_id || '|'
                         || to_char(t.date AT TIME ZONE 'UTC', 'YYYY-MM-DD') || '|'
                         || to_char(t.amount, 'FM9999999999999990.00') || '|'
                         || regexp_replace(btrim(t.description), '\\s+', ' ', 'g')
                        )::bytea
                    ),
                    'hex'
                )
                WHERE t.import_hash IS NOT NULL
                  AND t.account_id IS NOT NULL
                """
            )
        )
    # The batch account column follows Account.label's 120 (both dialects:
    # SQLite does not enforce the length, but the declared shape must mirror
    # the ORM's — the 0025 lesson). SQLite needs batch mode for the type
    # change; PG takes the plain ALTER.
    if conn.dialect.name == "postgresql":
        op.alter_column(
            "import_batches",
            "account",
            existing_type=sa.String(length=80),
            type_=sa.String(length=120),
            existing_nullable=False,
            existing_server_default=sa.text("''"),
        )
    else:
        with op.batch_alter_table("import_batches", schema=None) as batch_op:
            batch_op.alter_column(
                "account",
                existing_type=sa.String(length=80),
                type_=sa.String(length=120),
                existing_nullable=False,
                existing_server_default=sa.text("''"),
            )


def downgrade() -> None:
    """No-op: the old-form hashes are gone; a re-import recomputes them."""
    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        op.alter_column(
            "import_batches",
            "account",
            existing_type=sa.String(length=120),
            type_=sa.String(length=80),
            existing_nullable=False,
            existing_server_default=sa.text("''"),
        )
    else:
        with op.batch_alter_table("import_batches", schema=None) as batch_op:
            batch_op.alter_column(
                "account",
                existing_type=sa.String(length=120),
                type_=sa.String(length=80),
                existing_nullable=False,
                existing_server_default=sa.text("''"),
            )