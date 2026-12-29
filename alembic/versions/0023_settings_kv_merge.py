"""§12.7zzz8: the ``app_settings`` + ``kv_state`` merge.

The settings audit (note.md §12.7zxt candidate 1) found ``app_settings``
a redundant KV-shaped table: it held ONLY the four ``section:<name>``
settings rows while its twin ``kv_state`` held everything else
(the password hash, the bank-category aliases, the allocation
vocabulary, the watchlist state, the trading scalars). The merge gives
the app ONE KV table:

- ``kv_state`` GAINS ``updated_at`` (the ``app_settings`` parity column
  — the section-settings readers stamp it; the scalars' writers leave
  the insert default).
- The four ``section:<name>`` rows COPY from ``app_settings`` into
  ``kv_state`` (keyed 1:1 — an existing ``kv_state`` row of the same
  key wins; the copy is idempotent).
- ``app_settings`` is DROPPED.

Data-preserving: no value moves, only the home changes. ``core/db.py``'s
VaultDB DDL carries the same ``updated_at`` column (the parity contract
``tests/test_schema_parity.py`` pins).
"""

from __future__ import annotations

from typing import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0023_settings_kv_merge'
down_revision: str | None = '0022_payment_history_interest_legs'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- 1. kv_state gains the parity column -------------------------------
    with op.batch_alter_table('kv_state', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                'updated_at',
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text('CURRENT_TIMESTAMP'),
            )
        )

    # --- 2. the section settings copy into kv_state (keyed 1:1) ------------
    conn = op.get_bind()
    conn.execute(
        sa.text(
            """
            INSERT INTO kv_state (key, value, updated_at)
            SELECT app.key, app.value, app.updated_at
            FROM app_settings AS app
            WHERE NOT EXISTS (
                SELECT 1 FROM kv_state AS kv WHERE kv.key = app.key
            )
            """
        )
    )

    # --- 3. the redundant table drops ---------------------------------------
    op.drop_table('app_settings')


def downgrade() -> None:
    op.create_table(
        'app_settings',
        sa.Column('key', sa.String(length=64), primary_key=True),
        sa.Column('value', sa.Text(), nullable=False, server_default='{}'),
        sa.Column(
            'updated_at',
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text('CURRENT_TIMESTAMP'),
        ),
    )
    conn = op.get_bind()
    conn.execute(
        sa.text(
            """
            INSERT INTO app_settings (key, value, updated_at)
            SELECT kv.key, kv.value, kv.updated_at
            FROM kv_state AS kv
            WHERE kv.key LIKE 'section:%'
            """
        )
    )
    with op.batch_alter_table('kv_state', schema=None) as batch_op:
        batch_op.drop_column('updated_at')
