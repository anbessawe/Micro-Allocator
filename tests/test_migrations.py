"""Tests for the Alembic baseline migration and legacy database stamping."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from sqlalchemy import inspect, text

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///:memory:")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from alembic.autogenerate import compare_metadata  # noqa: E402
from alembic.runtime.migration import MigrationContext  # noqa: E402

from api import models  # noqa: E402,F401  (register ORM models)
from api.database import Base, build_engine  # noqa: E402
from api.migrations import run_migrations  # noqa: E402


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
        assert revision == "0007_tax_documents_form_type"
        assert marker == "kept"
        assert tables == set(Base.metadata.tables) | {"alembic_version"}
    finally:
        db_engine.dispose()
