"""
Database interface for the micro-allocator application.

This module provides a SQLite-based database interface with proper
Decimal serialization and edge-case handling. It automatically
selects between paper and live ledgers based on the ALPACA_PAPER
environment variable.
"""

import os
import sqlite3
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional, Dict, Any, List, Union
from pathlib import Path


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
        
        # Ensure parent directory exists
        db_path_obj = Path(db_path)
        db_path_obj.parent.mkdir(parents=True, exist_ok=True)
        
        # Store the database path
        self.db_path = str(db_path_obj)
        
        # Create connection (will be reused for performance)
        self._connection = None
        
        # Initialize the database if needed
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        """Get or create a database connection."""
        if self._connection is None:
            self._connection = sqlite3.connect(self.db_path)
            # Enable WAL mode for better concurrency
            self._connection.execute("PRAGMA journal_mode=WAL;")
            # Enable foreign key constraints
            self._connection.execute("PRAGMA foreign_keys=ON;")
        return self._connection

    def _init_db(self) -> None:
        """Initialize database tables and seed data."""
        conn = self._get_connection()
        
        # Create kv_state table with initial seed values
        conn.execute("""
            CREATE TABLE IF NOT EXISTS kv_state (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        
        # Seed kv_state table with default values if not already present
        seed_values = {
            "virtual_cap": "0.00",
            "paused": "false",
            "regime": "BULL",
            "tax_sgov_basis": "0.00"
        }
        
        for key, value in seed_values.items():
            # Check if the key exists, and if not, insert it
            cursor = conn.execute("SELECT 1 FROM kv_state WHERE key = ?", (key,))
            if not cursor.fetchone():
                conn.execute("INSERT INTO kv_state (key, value) VALUES (?, ?)", (key, value))
        
        # Create ledger table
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
                ref_id TEXT UNIQUE
            )
        """)
        
        # Create positions table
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
        
        # Create wash_locks table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS wash_locks (
                ticker TEXT PRIMARY KEY,
                unlock_date TEXT
            )
        """)
        
        # Commit all changes
        conn.commit()

    def get_state(self, key: str) -> str:
        """
        Get a state value by key.

        Args:
            key: The state key to retrieve

        Returns:
            The value associated with the key, or empty string if not found
        """
        conn = self._get_connection()
        cursor = conn.execute("SELECT value FROM kv_state WHERE key = ?", (key,))
        result = cursor.fetchone()
        return result[0] if result else ""

    def set_state(self, key: str, val: str) -> None:
        """
        Set a state value by key.

        Args:
            key: The state key to set
            val: The value to set for the key
        """
        conn = self._get_connection()
        conn.execute("INSERT OR REPLACE INTO kv_state (key, value) VALUES (?, ?)", (key, val))
        conn.commit()

    def has_ref(self, ref_id: str) -> bool:
        """
        Check if a reference ID already exists in the ledger.

        Args:
            ref_id: The reference ID to check

        Returns:
            True if the reference ID exists, False otherwise
        """
        conn = self._get_connection()
        cursor = conn.execute("SELECT 1 FROM ledger WHERE ref_id = ?", (ref_id,))
        return cursor.fetchone() is not None

    def get_engine_cash(self, engine: str) -> Decimal:
        """
        Calculate total cash balance for a given engine.

        Args:
            engine: The engine name to calculate cash for

        Returns:
            Total cash balance as Decimal
        """
        conn = self._get_connection()
        
        # Get all cash-related entries (DEPOSIT, DIVIDEND, PAYOUT)
        cursor = conn.execute("""
            SELECT usd FROM ledger 
            WHERE engine = ? AND kind IN ('DEPOSIT', 'DIVIDEND', 'PAYOUT')
        """, (engine,))
        
        total_cash = Decimal("0.00")
        for row in cursor.fetchall():
            total_cash += Decimal(row[0])
        
        # Subtract all BUY and SELL entries (which reduce cash)
        cursor = conn.execute("""
            SELECT usd FROM ledger 
            WHERE engine = ? AND kind IN ('BUY', 'SELL')
        """, (engine,))
        
        for row in cursor.fetchall():
            total_cash -= Decimal(row[0])
            
        return total_cash.quantize(Decimal("0.00"), rounding=ROUND_HALF_UP)

    def get_position(self, ticker: str, engine: str) -> Optional[Dict[str, Any]]:
        """
        Get position details for a ticker and engine.

        Args:
            ticker: The stock ticker
            engine: The engine name

        Returns:
            Dictionary containing position details or None if not found
        """
        conn = self._get_connection()
        cursor = conn.execute("""
            SELECT ticker, engine, shares, basis, stop_price 
            FROM positions 
            WHERE ticker = ? AND engine = ?
        """, (ticker, engine))
        
        result = cursor.fetchone()
        if result is None:
            return None
            
        # Convert to dictionary with proper types
        return {
            "ticker": result[0],
            "engine": result[1],
            "shares": Decimal(result[2]) if result[2] else Decimal("0.00"),
            "basis": Decimal(result[3]) if result[3] else Decimal("0.00"),
            "stop_price": Decimal(result[4]) if result[4] else None
        }