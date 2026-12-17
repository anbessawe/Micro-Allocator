"""
Database interface for the micro-allocator application.

This module provides a SQLite-based database interface with strict Decimal
serialization and explicit error handling. It automatically selects between
paper and live ledgers based on the ALPACA_PAPER environment variable.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional


CENT = Decimal("0.01")


def _parse_decimal(value: object, field: str) -> Decimal:
    """Parse a stored TEXT numeric value into a finite Decimal."""
    if value is None or value == "":
        return Decimal("0.00")
    try:
        parsed = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"Invalid decimal in {field}: {value!r}") from exc
    if not parsed.is_finite():
        raise ValueError(f"Non-finite decimal in {field}: {value!r}")
    return parsed


def _parse_money(value: object, field: str) -> Decimal:
    """Parse a stored TEXT money value and quantize to cents."""
    return _parse_decimal(value, field).quantize(CENT, rounding=ROUND_HALF_UP)


class VaultDB:
    """SQLite database interface for the micro-allocator ledger."""

    def __init__(self, db_path: Optional[str] = None) -> None:
        """
        Initialize the database connection.

        Args:
            db_path: Optional path to the database file. If None, resolves
                     automatically from the ALPACA_PAPER environment variable.
        """
        if db_path is None:
            paper_mode = os.getenv("ALPACA_PAPER", "true").strip().lower() == "true"
            db_path = (
                "data/paper_ledger.db" if paper_mode else "data/live_ledger.db"
            )

        if not isinstance(db_path, str) or not db_path:
            raise ValueError("db_path must be a non-empty string")

        if db_path != ":memory:":
            db_path_obj = Path(db_path)
            db_path_obj.parent.mkdir(parents=True, exist_ok=True)
            self.db_path = str(db_path_obj)
        else:
            self.db_path = ":memory:"

        self._connection: Optional[sqlite3.Connection] = None
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        """Get or create a database connection (autocommit mode)."""
        if self._connection is None:
            self._connection = sqlite3.connect(self.db_path, isolation_level=None)
            self._connection.execute("PRAGMA journal_mode=WAL;")
            self._connection.execute("PRAGMA foreign_keys=ON;")
            self._connection.execute("PRAGMA busy_timeout=5000;")
        return self._connection

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """
        Provide an atomic write transaction.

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
        """Initialize database tables, indexes and seed data."""
        conn = self._get_connection()

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS kv_state (
                key TEXT PRIMARY KEY,
                value TEXT
            )
            """
        )

        seed_values = {
            "virtual_cap": "0.00",
            "paused": "false",
            "regime": "BULL",
            "tax_sgov_basis": "0.00",
        }
        for key, value in seed_values.items():
            cursor = conn.execute("SELECT 1 FROM kv_state WHERE key = ?", (key,))
            if cursor.fetchone() is None:
                conn.execute(
                    "INSERT INTO kv_state (key, value) VALUES (?, ?)", (key, value)
                )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ref_registry (
                ref_id TEXT PRIMARY KEY,
                ts TEXT
            )
            """
        )

        conn.execute(
            """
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
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ledger_ref ON ledger(ref_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ledger_ts ON ledger(ts)")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS positions (
                ticker TEXT,
                engine TEXT,
                shares TEXT,
                basis TEXT,
                stop_price TEXT,
                PRIMARY KEY (ticker, engine)
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS wash_locks (
                ticker TEXT PRIMARY KEY,
                unlock_date TEXT
            )
            """
        )

        # Backfill the idempotency registry from pre-existing ledger rows so
        # older databases keep their duplicate protection.
        conn.execute(
            """
            INSERT OR IGNORE INTO ref_registry (ref_id, ts)
            SELECT ref_id, MIN(ts) FROM ledger
            WHERE ref_id IS NOT NULL AND ref_id <> ''
            GROUP BY ref_id
            """
        )

    def get_state(self, key: str) -> str:
        """Return a state value by key, or an empty string if absent."""
        conn = self._get_connection()
        cursor = conn.execute(
            "SELECT value FROM kv_state WHERE key = ?", (key,)
        )
        result = cursor.fetchone()
        return str(result[0]) if result and result[0] is not None else ""

    def set_state(self, key: str, val: str) -> None:
        """Set a state value by key (atomic single-row upsert)."""
        if not isinstance(key, str) or not key:
            raise ValueError("state key must be a non-empty string")
        conn = self._get_connection()
        conn.execute(
            "INSERT OR REPLACE INTO kv_state (key, value) VALUES (?, ?)",
            (key, str(val)),
        )

    def has_ref(self, ref_id: str) -> bool:
        """Return True if the logical transaction reference was already applied."""
        conn = self._get_connection()
        cursor = conn.execute(
            "SELECT 1 FROM ref_registry WHERE ref_id = ?", (ref_id,)
        )
        return cursor.fetchone() is not None

    def register_ref(
        self, conn: sqlite3.Connection, ref_id: str, ts: str
    ) -> None:
        """
        Insert the idempotency key for a logical transaction.

        Must be called inside a transaction() block. Raises
        sqlite3.IntegrityError if the reference already exists.
        """
        conn.execute(
            "INSERT INTO ref_registry (ref_id, ts) VALUES (?, ?)",
            (ref_id, ts),
        )

    def get_engine_cash(self, engine: str) -> Decimal:
        """
        Calculate total cash balance for a given engine.

        Cash inflows are DEPOSIT, DIVIDEND and SELL proceeds; cash outflows are
        BUY and PAYOUT. SHADOW_VOO rows are tracked separately and do not
        affect engine cash. Every value is parsed in Python as Decimal (never
        SUM()ed in SQLite, which would coerce TEXT money to float).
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
        for (usd,) in cursor.fetchall():
            total_cash += _parse_decimal(usd, "ledger.usd")

        cursor = conn.execute(
            """
            SELECT usd FROM ledger
            WHERE engine = ? AND kind IN ('BUY', 'PAYOUT')
            """,
            (engine,),
        )
        for (usd,) in cursor.fetchall():
            total_cash -= _parse_decimal(usd, "ledger.usd")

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
        return self._row_to_position(result)

    def get_positions(self) -> List[Dict[str, Any]]:
        """Return all open positions ordered by engine and ticker."""
        conn = self._get_connection()
        rows = conn.execute(
            """
            SELECT ticker, engine, shares, basis, stop_price
            FROM positions
            ORDER BY engine, ticker
            """
        ).fetchall()
        return [self._row_to_position(row) for row in rows]

    @staticmethod
    def _row_to_position(row: Any) -> Dict[str, Any]:
        raw_stop = row[4]
        return {
            "ticker": str(row[0]),
            "engine": str(row[1]),
            "shares": _parse_decimal(row[2], "positions.shares"),
            "basis": _parse_money(row[3], "positions.basis"),
            "stop_price": (
                _parse_decimal(raw_stop, "positions.stop_price")
                if raw_stop not in (None, "")
                else None
            ),
        }

    def get_held_tickers(self) -> List[str]:
        """Return the distinct tickers with an open tracked position."""
        conn = self._get_connection()
        rows = conn.execute(
            "SELECT DISTINCT ticker FROM positions ORDER BY ticker"
        ).fetchall()
        return [str(row[0]) for row in rows if row[0]]

    def get_wash_locks(self) -> List[Dict[str, str]]:
        """Return all wash-sale lockout rows ordered by unlock date."""
        conn = self._get_connection()
        rows = conn.execute(
            """
            SELECT ticker, unlock_date FROM wash_locks
            ORDER BY unlock_date, ticker
            """
        ).fetchall()
        return [
            {"ticker": str(ticker), "unlock_date": str(unlock_date)}
            for ticker, unlock_date in rows
        ]

    def get_recent_ledger(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Return the most recent ledger entries with parsed Decimal values."""
        if not isinstance(limit, int) or limit <= 0:
            raise ValueError("limit must be a positive integer")
        capped_limit = min(limit, 500)

        conn = self._get_connection()
        rows = conn.execute(
            """
            SELECT id, ts, kind, ticker, engine, usd, shares, pnl, ref_id
            FROM ledger
            ORDER BY id DESC
            LIMIT ?
            """,
            (capped_limit,),
        ).fetchall()
        return [
            {
                "id": int(row[0]),
                "ts": str(row[1] or ""),
                "kind": str(row[2] or ""),
                "ticker": str(row[3] or ""),
                "engine": str(row[4] or ""),
                "usd": _parse_money(row[5], "ledger.usd"),
                "shares": _parse_decimal(row[6], "ledger.shares"),
                "pnl": _parse_money(row[7], "ledger.pnl"),
                "ref_id": str(row[8] or ""),
            }
            for row in rows
        ]
