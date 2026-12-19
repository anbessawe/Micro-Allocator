"""Alembic environment for the micro-allocator schema.

The database URL is resolved in this order:
1. ``config.attributes["database_url"]`` (set by ``api.migrations.run_migrations``)
2. ``sqlalchemy.url`` in the Alembic config (normally empty)
3. ``api.config.get_settings().database_url`` (``DATABASE_URL`` env / ``.env``)
"""

from __future__ import annotations

import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api import models  # noqa: E402,F401  (register ORM models)
from api.config import get_settings  # noqa: E402
from api.database import Base  # noqa: E402

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _database_url() -> str:
    """Return the database URL to migrate."""
    url = config.attributes.get("database_url")
    if url:
        return str(url)
    configured = config.get_main_option("sqlalchemy.url", default="") or ""
    if configured.strip():
        return configured.strip()
    return get_settings().database_url


def _configure_context(connection, *, url: str | None = None) -> None:
    """Apply shared context options (type comparison + SQLite batch mode)."""
    options = {
        "target_metadata": target_metadata,
        "compare_type": True,
        "render_as_batch": True,
    }
    if connection is not None:
        options["connection"] = connection
    else:
        options["url"] = url
        options["literal_binds"] = True
        options["dialect_opts"] = {"paramstyle": "named"}
    context.configure(**options)


def run_migrations_offline() -> None:
    """Emit SQL to stdout without connecting to a database."""
    _configure_context(None, url=_database_url())
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations against a live database connection."""
    provided_connection = config.attributes.get("connection")
    if provided_connection is not None:
        _configure_context(provided_connection)
        with context.begin_transaction():
            context.run_migrations()
        return

    connectable = engine_from_config(
        {"sqlalchemy.url": _database_url()},
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        _configure_context(connection)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
