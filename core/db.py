"""
Database interface for the micro-allocator application.

This module provides a SQLite-based database interface with strict Decimal
serialization and explicit error handling. It automatically selects between
paper and live ledgers based on the ALPACA_PAPER environment variable.

``SQLAlchemyVaultDB`` exposes the same VaultDB surface on top of the API's
SQLAlchemy engine/session (PostgreSQL in production), so the deterministic
engine loop and the CLI runner can operate on the same ledger the web app
reads — including the persisted ``trading_mode`` in ``kv_state``.

NOTE: ``core/`` must never import ``ai``, ``ollama``, ``httpx``, ``requests``
or ``edgar``; the SQLAlchemy adapter imports only ``sqlalchemy`` and lazily
imports the API ORM models.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from sqlalchemy import text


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
                value TEXT,
                updated_at TIMESTAMP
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


def _sql_string(value: object) -> str:
    """Coerce a Decimal into its plain TEXT representation."""
    return format(value, "f") if isinstance(value, Decimal) else str(value)


class _SQLAlchemyCursor:
    """
    PEP 249-style cursor over a SQLAlchemy connection.

    The shared ledger SQL (core/ledger.py, ops/scorecard.py) was written for
    sqlite3's DB-API, using ``?`` placeholders. This cursor adapts them for
    any SQLAlchemy backend (``%s`` on PostgreSQL) so the deterministic engine
    loop and scorecard run unchanged against the API database.
    """

    def __init__(self, connection: Any) -> None:
        self._connection = connection
        self._result: Any = None
        self._dialect = connection.dialect.name

    @staticmethod
    def _normalize(sql: str, params: Any) -> tuple:
        if not isinstance(sql, str):
            raise TypeError("sql must be a string")
        if params is None:
            args: tuple = ()
        elif isinstance(params, dict):
            args = params
        elif isinstance(params, (list, tuple)):
            args = tuple(params)
        else:
            raise TypeError(f"params must be a sequence or mapping, got {type(params)!r}")
        return sql, args

    def execute(self, sql: str, params: Any = ()) -> _SQLAlchemyCursor:
        import re

        statement, args = self._normalize(sql, params)
        # The shared ledger SQL uses SQLite upsert syntax; translate it for
        # PostgreSQL so core/ledger.py and core/db.py run on either backend.
        # SQLite applies the conflict clause after the column list, so
        # "INSERT INTO t (cols) VALUES (...) ON CONFLICT DO ..." is the
        # equivalent rewrite and is valid on both dialects.
        if self._dialect == "postgresql":
            is_replace = "INSERT OR REPLACE" in sql
            is_upsert = is_replace or "INSERT OR IGNORE" in sql
            statement = statement.replace("INSERT OR REPLACE", "INSERT")
            statement = statement.replace("INSERT OR IGNORE", "INSERT")
            if is_upsert:
                # Attach the conflict clause at the end of the statement.
                # PostgreSQL requires an explicit conflict target and a SET
                # list after DO UPDATE; the only INSERT OR REPLACE call site
                # (positions in core/ledger.py) rewrites every non-key
                # column with excluded.*.
                if is_replace:
                    conflict = (
                        "ON CONFLICT (ticker, engine) DO UPDATE SET "
                        "shares = excluded.shares, basis = excluded.basis, "
                        "stop_price = excluded.stop_price"
                    )
                else:
                    conflict = "ON CONFLICT DO NOTHING"
                statement = statement.rstrip() + " " + conflict
        # Convert sqlite3-style ? placeholders to named :p{n} binds, which
        # SQLAlchemy accepts on every backend.
        counter = {"n": -1}

        def _sub(_m: re.Match) -> str:
            counter["n"] += 1
            return f":p{counter['n']}"

        statement = re.sub(r"\?", _sub, statement)
        if isinstance(args, dict):
            bind: Any = dict(args)
        elif args:
            bind = {f"p{i}": value for i, value in enumerate(args)}
        else:
            bind = {}
        self._result = self._connection.execute(text(statement), bind)
        return self

    def fetchall(self) -> list:
        return list(self._result.all())

    def fetchone(self) -> Optional[tuple]:
        return self._result.first()

    def close(self) -> None:
        pass


class SQLAlchemyVaultDB:
    """
    VaultDB-compatible adapter over the API's SQLAlchemy engine/session.

    Exposes the same public surface as :class:`VaultDB` (get_state, set_state,
    has_ref, register_ref, get_engine_cash, get_position(s), get_held_tickers,
    get_wash_locks, get_recent_ledger, transaction) but is backed by the
    shared ORM session, so trades recorded through this adapter land in the
    same PostgreSQL (or SQLite) ledger the web app displays. All money is
    Decimal; the ORM column types handle serialization.
    """

    def __init__(self, session: Any) -> None:
        if session is None:
            raise ValueError("session must be a SQLAlchemy Session")
        self.session = session

    def _get_connection(self) -> _SQLAlchemyCursor:
        """
        DB-API-style cursor over the session connection.

        Raw SQL callers (core/ledger.py, ops/scorecard.py) use ``?``
        placeholders and tuple params; the cursor adapts them per backend.
        """
        return _SQLAlchemyCursor(self.session.connection())

    @contextmanager
    def transaction(self) -> Iterator[_SQLAlchemyCursor]:
        """Atomic write transaction; a mid-way failure rolls back cleanly."""
        cursor = self._get_connection()
        try:
            yield cursor
            self.session.flush()
        except Exception:
            self.session.rollback()
            raise

    def commit(self) -> None:
        """Persist pending changes (SQLite adapter autocommits instead)."""
        self.session.flush()
        self.session.commit()

    def close(self) -> None:
        """No-op: the owning session controls the connection lifetime."""

    def get_state(self, key: str) -> str:
        from api.models import KVState

        row = self.session.get(KVState, key)
        return str(row.value) if row is not None and row.value is not None else ""

    def set_state(self, key: str, val: str) -> None:
        from api.models import KVState

        if not isinstance(key, str) or not key:
            raise ValueError("state key must be a non-empty string")
        row = self.session.get(KVState, key)
        if row is None:
            self.session.add(KVState(key=key, value=str(val)))
        else:
            row.value = str(val)
        self.session.flush()

    def has_ref(self, ref_id: str) -> bool:
        from api.models import RefRegistry

        if not isinstance(ref_id, str) or not ref_id:
            raise ValueError("ref_id must be a non-empty string")
        return self.session.get(RefRegistry, ref_id) is not None

    def register_ref(
        self, conn: Any, ref_id: str, ts: str
    ) -> None:
        """Register an idempotency key; raises on duplicates."""
        from api.models import RefRegistry

        self.session.add(RefRegistry(ref_id=ref_id, ts=str(ts)))
        self.session.flush()

    def get_engine_cash(self, engine: str) -> Decimal:
        """
        Total cash balance for an engine: DEPOSIT/DIVIDEND/SELL minus
        BUY/PAYOUT, summed in Python so money never passes through SQL
        aggregation (which would coerce to float).
        """
        from api.models import LedgerEntry

        if not isinstance(engine, str) or not engine:
            raise ValueError("engine must be a non-empty string")
        rows = self.session.query(LedgerEntry.engine, LedgerEntry.kind, LedgerEntry.usd).filter(
            LedgerEntry.engine == engine,
            LedgerEntry.kind.in_(("DEPOSIT", "DIVIDEND", "SELL", "BUY", "PAYOUT")),
        ).all()
        total = Decimal("0.00")
        for _engine, kind, usd in rows:
            amount = _parse_decimal(usd, "ledger.usd")
            if kind in ("DEPOSIT", "DIVIDEND", "SELL"):
                total += amount
            else:
                total -= amount
        return total.quantize(CENT, rounding=ROUND_HALF_UP)

    def get_position(self, ticker: str, engine: str) -> Optional[Dict[str, Any]]:
        from api.models import Position

        if not isinstance(ticker, str) or not ticker:
            raise ValueError("ticker must be a non-empty string")
        if not isinstance(engine, str) or not engine:
            raise ValueError("engine must be a non-empty string")
        position = self.session.get(Position, (ticker, engine))
        if position is None:
            return None
        return self._row_to_position(
            (position.ticker, position.engine, position.shares, position.basis, position.stop_price)
        )

    def get_positions(self) -> List[Dict[str, Any]]:
        from api.models import Position

        rows = (
            self.session.query(Position)
            .order_by(Position.engine, Position.ticker)
            .all()
        )
        return [
            self._row_to_position(
                (row.ticker, row.engine, row.shares, row.basis, row.stop_price)
            )
            for row in rows
        ]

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
        from api.models import Position

        from sqlalchemy import select

        rows = self.session.execute(
            select(Position.ticker).distinct().order_by(Position.ticker)
        ).all()
        return [str(row[0]) for row in rows if row[0]]

    def get_wash_locks(self) -> List[Dict[str, str]]:
        from api.models import WashLock

        rows = (
            self.session.query(WashLock)
            .order_by(WashLock.unlock_date, WashLock.ticker)
            .all()
        )
        return [
            {"ticker": str(row.ticker), "unlock_date": str(row.unlock_date)}
            for row in rows
        ]

    def get_recent_ledger(self, limit: int = 20) -> List[Dict[str, Any]]:
        from api.models import LedgerEntry

        if not isinstance(limit, int) or limit <= 0:
            raise ValueError("limit must be a positive integer")
        capped_limit = min(limit, 500)
        rows = (
            self.session.query(LedgerEntry)
            .order_by(LedgerEntry.id.desc())
            .limit(capped_limit)
            .all()
        )
        return [
            {
                "id": int(row.id),
                "ts": str(row.ts or ""),
                "kind": str(row.kind or ""),
                "ticker": str(row.ticker or ""),
                "engine": str(row.engine or ""),
                "usd": _parse_money(row.usd, "ledger.usd"),
                "shares": _parse_decimal(row.shares, "ledger.shares"),
                "pnl": _parse_money(row.pnl, "ledger.pnl"),
                "ref_id": str(row.ref_id or ""),
            }
            for row in rows
        ]
