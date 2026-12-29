"""Tests for the Alembic baseline migration and legacy database stamping."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from sqlalchemy import inspect, text

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext

from api import models  # noqa: F401  (register ORM models)
from api.database import Base, build_engine
from api.migrations import run_migrations


def test_baseline_migration_matches_orm_models(tmp_path):
    """A fresh migrated database has exactly the schema the models declare."""
    db_engine = build_engine(f"sqlite+pysqlite:///{tmp_path / 'fresh.db'}")
    try:
        run_migrations(db_engine)

        with db_engine.connect() as conn:
            tables = set(inspect(conn).get_table_names())
        assert tables == set(Base.metadata.tables) | {"alembic_version"}

        with db_engine.connect() as conn:
            context = MigrationContext.configure(
                conn, opts={"compare_type": True, "render_as_batch": True}
            )
            assert compare_metadata(context, Base.metadata) == []
    finally:
        db_engine.dispose()


def test_legacy_database_is_stamped_without_losing_data(tmp_path):
    """A pre-Alembic database is stamped at head, not rebuilt."""
    db_engine = build_engine(f"sqlite+pysqlite:///{tmp_path / 'legacy.db'}")
    try:
        Base.metadata.create_all(bind=db_engine)
        with db_engine.begin() as conn:
            conn.execute(
                text("INSERT INTO kv_state (key, value) VALUES ('marker', 'kept')")
            )

        run_migrations(db_engine)
        # Re-running is a no-op (idempotent startup path).
        run_migrations(db_engine)

        with db_engine.connect() as conn:
            revision = conn.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            marker = conn.execute(
                text("SELECT value FROM kv_state WHERE key = 'marker'")
            ).scalar_one()
            tables = set(inspect(conn).get_table_names())
        assert revision == "0025_money_column_type"
        assert marker == "kept"
        assert tables == set(Base.metadata.tables) | {"alembic_version"}
    finally:
        db_engine.dispose()


def test_settings_kv_merge_copies_app_settings_then_drops(tmp_path):
    """§12.7zzz8: a production DB at 0022 migrates the section settings.

    The stamped-at-head path above simulates a PRE-Alembic database; this
    pin simulates the real production upgrade path — a database whose
    alembic_version sits at 0022 (the baseline-era schema with
    ``app_settings`` present). It carries a section-settings row plus a
    pre-existing ``kv_state`` row of the SAME key (the copy must not
    overwrite it), then migrates and checks both contracts.
    """
    db_engine = build_engine(f"sqlite+pysqlite:///{tmp_path / 'prod-0022.db'}")
    try:
        # The 0022-era schema: kv_state + app_settings, tracked at 0022.
        with db_engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE kv_state ("
                    "key TEXT PRIMARY KEY, value TEXT)"
                )
            )
            conn.execute(
                text(
                    "CREATE TABLE app_settings ("
                    "key TEXT PRIMARY KEY, value TEXT NOT NULL, "
                    "updated_at TIMESTAMP NOT NULL)"
                )
            )
            conn.execute(
                text(
                    "CREATE TABLE alembic_version (version_num VARCHAR(32) "
                    "NOT NULL PRIMARY KEY)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO alembic_version (version_num) "
                    "VALUES ('0022_payment_history_interest_legs')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO kv_state (key, value) "
                    "VALUES ('section:overall', '{\"forecast_months\": 99}')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO app_settings (key, value, updated_at) "
                    "VALUES ('section:overall', "
                    "'{\"forecast_months\": 12}', '2026-01-01 00:00:00'), "
                    "('section:incomes', '{\"budget_targets\": {}}', "
                    "'2026-01-01 00:00:00')"
                )
            )
            # The 0024 FK rebuild touches ``income_allocations`` — give the
            # fixture the baseline-era shape so the migration's copy runs
            # (the transactions FK rewrites skip absent tables).
            conn.execute(
                text(
                    "CREATE TABLE income_allocations ("
                    "id INTEGER NOT NULL PRIMARY KEY, "
                    "transaction_id INTEGER NOT NULL, "
                    "allocation VARCHAR(80) NOT NULL, "
                    "amount VARCHAR(96) NOT NULL)"
                )
            )
            # The two transactions FKs 0024 rewrites — the 0022-era shapes
            # (named, no ON DELETE). import_batches/transfers stand in as
            # the referred tables.
            conn.execute(text("CREATE TABLE import_batches (id INTEGER NOT NULL PRIMARY KEY)"))
            conn.execute(text("CREATE TABLE transfers (id INTEGER NOT NULL PRIMARY KEY)"))
            conn.execute(
                text(
                    "CREATE TABLE transactions ("
                    "id INTEGER NOT NULL PRIMARY KEY, "
                    "amount VARCHAR(96) NOT NULL, "
                    "import_batch_id INTEGER, "
                    "transfer_pair_id INTEGER, "
                    "CONSTRAINT fk_transactions_import_batch_id "
                    "FOREIGN KEY(import_batch_id) REFERENCES import_batches (id), "
                    "CONSTRAINT fk_transactions_transfer_pair_id "
                    "FOREIGN KEY(transfer_pair_id) REFERENCES transfers (id))"
                )
            )

        run_migrations(db_engine)

        with db_engine.connect() as conn:
            tables = set(inspect(conn).get_table_names())
            revision = conn.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            overall = conn.execute(
                text("SELECT value FROM kv_state WHERE key = 'section:overall'")
            ).scalar_one()
            incomes = conn.execute(
                text("SELECT value FROM kv_state WHERE key = 'section:incomes'")
            ).scalar_one()
        # The table drops, the copied row arrives — and the PRE-EXISTING
        # kv_state row of the same key wins (the copy is insert-only).
        assert revision == "0025_money_column_type"
        assert "app_settings" not in tables
        assert incomes == '{"budget_targets": {}}'
        assert overall == '{"forecast_months": 99}'
    finally:
        db_engine.dispose()


def test_money_column_type_migration_is_a_pg_noop_on_sqlite(tmp_path) -> None:
    """§12.7zzz13: 0025 aligns the column to the ORM's declared money type.

    On PostgreSQL the divergent ``income_allocations.amount`` (VARCHAR(96)
    — 0024's raw rebuild hardcoded the pre-Alembic shape) becomes
    NUMERIC(18,2), the type ``MoneyColumn`` declares. On SQLite the declared
    shape IS ``String(96)`` and parity holds — the revision is a clean
    no-op and the ORM↔migration parity (compare_metadata) stays green.
    """
    db_engine = build_engine(f"sqlite+pysqlite:///{tmp_path / 'money.db'}")
    try:
        run_migrations(db_engine)
        with db_engine.connect() as conn:
            revision = conn.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
        assert revision == "0025_money_column_type"

        # The migrated schema matches the models EXACTLY — including the
        # money column's type (the declared String(96) is the SQLite shape).
        with db_engine.connect() as conn:
            context = MigrationContext.configure(
                conn, opts={"compare_type": True, "render_as_batch": True}
            )
            assert compare_metadata(context, Base.metadata) == []
    finally:
        db_engine.dispose()
