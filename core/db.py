"""
Database interface for the micro-allocator application.

This module provides a SQLite-based database interface with proper
Decimal serialization and edge-case handling. It automatically
selects between paper and live ledgers based on the ALPACA_PAPER
environment variable.
"""

import os
import sqlite3
from contextlib import contextmanager
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional, Dict, Any, Iterator
from pathlib import Path


CENT = Decimal("0.01")


class VaultDB:
    """SQLite database interface for the micro-allocator."""

    def __init__(self, db_path: Optional[str] = None):
        """
        Initialize the database connection.

        Args:
            db_path: Optional path to the database file. If None, resolves
                     automatically from ALPACA_PAPER environment variable.
        """
        if db_path is None:
            # Resolve automatically from ALPACA_PAPER env var
            paper_mode = os.getenv("ALPACA_PAPER", "true").lower() == "true"
            db_path = "data/paper_ledger.db" if paper_mode else "data/live_ledger.db"

        # :memory: has no parent directory to create
        if db_path != ":memory:":
            db_path_obj = Path(db_path)
            db_path_obj.parent.mkdir(parents=True, exist_ok=True)
            self.db_path = str(db_path_obj)
        else:
            self.db_path = ":memory:"

        # Connection is created lazily and reused for the lifetime of this object
        self._connection: Optional[sqlite3.Connection] = None

        # Initialize the database if needed
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        """Get or create a database connection (autocommit mode)."""
        if self._connection is None:
            # isolation_level=None puts sqlite in autocommit mode; multi-row
            # writes are wrapped explicitly via transaction().
            self._connection = sqlite3.connect(self.db_path, isolation_level=None)
            self._connection.execute("PRAGMA journal_mode=WAL;")
            self._connection.execute("PRAGMA foreign_keys=ON;")
        return self._connection

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """
        Context manager providing an atomic write transaction.

        All ledger mutations that touch multiple rows MUST be performed inside
        this context so a mid-way failure rolls back cleanly.
        """
        conn = self._get_connection()
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    def close(self) -> None:
        """Close the underlying connection if open."""
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def _init_db(self) -> None:
        """Initialize database tables and seed data."""
        conn = self._get_connection()

        conn.execute("""
            CREATE TABLE IF NOT EXISTS kv_state (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)

        seed_values = {
            "virtual_cap": "0.00",
            "paused": "false",
            "regime": "BULL",
            "tax_sgov_basis": "0.00",
        }

        for key, value in seed_values.items():
            cursor = conn.execute("SELECT 1 FROM kv_state WHERE key = ?", (key,))
            if not cursor.fetchone():
                conn.execute(
                    "INSERT INTO kv_state (key, value) VALUES (?, ?)", (key, value)
                )

        # Idempotency registry: one row per logical transaction reference.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS ref_registry (
                ref_id TEXT PRIMARY KEY,
                ts TEXT
            )
        """)

        # Ledger rows intentionally do NOT enforce UNIQUE(ref_id) because a
        # single logical transaction (e.g. a deposit split) writes several rows.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS ledger (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT,
                kind TEXT,
                ticker TEXT,
                engine TEXT,
                usd TEXT,
                shares TEXT,
                pnl TEXT,
                ref_id TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ledger_ref ON ledger(ref_id)")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS positions (
                ticker TEXT,
                engine TEXT,
                shares TEXT,
                basis TEXT,
                stop_price TEXT,
                PRIMARY KEY (ticker, engine)
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS wash_locks (
                ticker TEXT PRIMARY KEY,
                unlock_date TEXT
            )
        """)

        # Backfill the idempotency registry from any pre-existing ledger rows
        # so older databases keep their duplicate protection.
        conn.execute("""
            INSERT OR IGNORE INTO ref_registry (ref_id, ts)
            SELECT ref_id, MIN(ts) FROM ledger
            WHERE ref_id IS NOT NULL AND ref_id <> ''
            GROUP BY ref_id
        """)

    def get_state(self, key: str) -> str:
        """Return a state value by key, or empty string if absent."""
        conn = self._get_connection()
        cursor = conn.execute("SELECT value FROM kv_state WHERE key = ?", (key,))
        result = cursor.fetchone()
        return result[0] if result else ""

    def set_state(self, key: str, val: str) -> None:
        """Set a state value by key (atomic single-row upsert)."""
        conn = self._get_connection()
        conn.execute(
            "INSERT OR REPLACE INTO kv_state (key, value) VALUES (?, ?)", (key, val)
        )

    def has_ref(self, ref_id: str) -> bool:
        """Return True if the logical transaction reference was already applied."""
        conn = self._get_connection()
        cursor = conn.execute("SELECT 1 FROM ref_registry WHERE ref_id = ?", (ref_id,))
        return cursor.fetchone() is not None

    def register_ref(self, conn: sqlite3.Connection, ref_id: str, ts: str) -> None:
        """
        Insert the idempotency key for a logical transaction.

        Must be called inside a transaction() block. Raises sqlite3.IntegrityError
        if the reference already exists (protects against concurrent writers).
        """
        conn.execute(
            "INSERT INTO ref_registry (ref_id, ts) VALUES (?, ?)", (ref_id, ts)
        )

    def get_engine_cash(self, engine: str) -> Decimal:
        """
        Calculate total cash balance for a given engine.

        Cash inflows are DEPOSIT, DIVIDEND and SELL proceeds; cash outflows are
        BUY and PAYOUT. SHADOW_VOO rows are tracked separately and do not affect
        engine cash. Every value is parsed as Decimal in Python (never SUM()ed
        in SQLite, which would coerce TEXT money to float).
        """
        conn = self._get_connection()

        total_cash = Decimal("0.00")

        cursor = conn.execute(
            """
            SELECT usd FROM ledger
            WHERE engine = ? AND kind IN ('DEPOSIT', 'DIVIDEND', 'SELL')
            """,
            (engine,),
        )
        for row in cursor.fetchall():
            if row[0] not in (None, ""):
                total_cash += Decimal(row[0])

        cursor = conn.execute(
            """
            SELECT usd FROM ledger
            WHERE engine = ? AND kind IN ('BUY', 'PAYOUT')
            """,
            (engine,),
        )
        for row in cursor.fetchall():
            if row[0] not in (None, ""):
                total_cash -= Decimal(row[0])

        return total_cash.quantize(CENT, rounding=ROUND_HALF_UP)

    def get_position(self, ticker: str, engine: str) -> Optional[Dict[str, Any]]:
        """
        Get position details for a ticker and engine.

        ``basis`` is the total cost basis of the position (not per-share).
        """
        conn = self._get_connection()
        cursor = conn.execute(
            """
            SELECT ticker, engine, shares, basis, stop_price
            FROM positions
            WHERE ticker = ? AND engine = ?
            """,
            (ticker, engine),
        )

        result = cursor.fetchone()
        if result is None:
            return None

        return {
            "ticker": result[0],
            "engine": result[1],
            "shares": Decimal(result[2]) if result[2] else Decimal("0.00"),
            "basis": Decimal(result[3]) if result[3] else Decimal("0.00"),
            "stop_price": Decimal(result[4]) if result[4] else None,
        }
