"""Parity between ``core.db.VaultDB``'s hand-written SQLite DDL and the ORM.

``VaultDB`` creates five legacy tables (``kv_state``, ``ref_registry``,
``ledger``, ``positions``, ``wash_locks``) with raw ``CREATE TABLE``
statements, while ``api/models.py`` declares the same tables for SQLAlchemy.
The Alembic migrations are pinned to the ORM by ``test_migrations.py``, but
nothing pinned the ``core/db.py`` DDL to it — a column added on one side and
not the other would silently break the paper/live SQLite ledger path (or the
SQLAlchemy adapter used in production). This test closes that gap.
"""

from __future__ import annotations

from api import models  # noqa: F401  (register ORM models)
from api.database import Base
from core.db import VaultDB

#: Tables created both by VaultDB's raw DDL and by the ORM.
SHARED_TABLES = (
    "kv_state",
    "ref_registry",
    "ledger",
    "positions",
    "wash_locks",
)


def _sqlite_columns(db: VaultDB, table: str) -> list[str]:
    conn = db._get_connection()
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return [row[1] for row in rows]


def test_vaultdb_sqlite_ddl_matches_orm_columns() -> None:
    """Every shared table has the same columns (same order) in both layers."""
    db = VaultDB(":memory:")
    try:
        for table in SHARED_TABLES:
            ddl_columns = _sqlite_columns(db, table)
            orm_columns = [
                column.name for column in Base.metadata.tables[table].columns
            ]
            assert ddl_columns == orm_columns, (
                f"core/db.py DDL for '{table}' drifted from api/models.py: "
                f"{ddl_columns} != {orm_columns}"
            )
    finally:
        db.close()
