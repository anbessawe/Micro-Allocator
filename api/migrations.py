"""Programmatic Alembic migration runner for the application database.

``init_db`` calls :func:`run_migrations` on PostgreSQL so schema changes ship
as reviewed Alembic revisions instead of ``create_all`` (which never alters
existing tables). SQLite test/local databases keep using ``create_all`` for
speed; ``tests/test_migrations.py`` runs these migrations against SQLite to
prove the revision matches the ORM models.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

ROOT = Path(__file__).resolve().parent.parent

#: Tables that identify a database created before Alembic was introduced.
LEGACY_TABLES = frozenset({"ledger"})

#: Arbitrary constant key for the PostgreSQL advisory lock that serializes
#: concurrent migrations (e.g. the web and scheduler containers booting).
MIGRATION_LOCK_KEY = 0x6D6963726F  # "micro"


def _config(database_url: str) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    cfg.attributes["database_url"] = database_url
    return cfg


def _needs_legacy_stamp(db_engine: Engine) -> bool:
    """True when tables exist but Alembic has never tracked this database."""
    with db_engine.connect() as conn:
        tables = set(inspect(conn).get_table_names())
    return "alembic_version" not in tables and bool(tables & LEGACY_TABLES)


def run_migrations(db_engine: Optional[Engine] = None) -> None:
    """Upgrade the database schema to the latest Alembic revision.

    Databases created before Alembic was adopted are stamped at ``head`` first:
    the baseline revision mirrors that exact schema, so stamping avoids
    re-creating existing tables while enabling future incremental revisions.
    """
    from api.database import engine as default_engine

    target_engine = db_engine or default_engine
    database_url = target_engine.url.render_as_string(hide_password=False)
    cfg = _config(database_url)
    is_postgres = target_engine.dialect.name == "postgresql"

    if not is_postgres:
        if _needs_legacy_stamp(target_engine):
            command.stamp(cfg, "head")
        command.upgrade(cfg, "head")
        return

    # Session-level advisory lock on a dedicated connection: held until the
    # explicit unlock in ``finally`` (commits do not release session locks).
    with target_engine.connect() as lock_conn:
        lock_conn.execute(
            text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATION_LOCK_KEY}
        )
        lock_conn.commit()
        try:
            if _needs_legacy_stamp(target_engine):
                command.stamp(cfg, "head")
            command.upgrade(cfg, "head")
        finally:
            lock_conn.execute(
                text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_LOCK_KEY}
            )
            lock_conn.commit()
