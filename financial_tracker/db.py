"""
Database interface for the comprehensive financial tracker.
"""

import os
import sqlite3
from contextlib import contextmanager
from decimal import Decimal
from typing import Optional, Dict, Any, Iterator, List
from pathlib import Path
from datetime import datetime

from financial_tracker.models import Transaction, ChildSupportPayment


class FinancialDB:
    """SQLite database interface for the comprehensive financial tracker."""
    
    def __init__(self, db_path: Optional[str] = None):
        """
        Initialize the database connection.
        
        Args:
            db_path: Optional path to the database file. Defaults to financial.db
        """
        if db_path is None:
            db_path = "data/financial_tracker.db"
            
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
        
        All financial data mutations that touch multiple rows MUST be performed inside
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
        
        # Create financial categories table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS financial_categories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                description TEXT,
                is_income BOOLEAN DEFAULT FALSE,
                parent_category TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Create transactions table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TIMESTAMP NOT NULL,
                description TEXT NOT NULL,
                amount DECIMAL(15,2) NOT NULL,
                category TEXT NOT NULL,
                subcategory TEXT,
                is_child_support BOOLEAN DEFAULT FALSE,
                source TEXT DEFAULT 'Manual',
                notes TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Create child support payments table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS child_support_payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TIMESTAMP NOT NULL,
                amount DECIMAL(15,2) NOT NULL,
                payer TEXT,
                recipient TEXT,
                case_number TEXT,
                notes TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Create financial summaries table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS financial_summaries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                period_start TIMESTAMP NOT NULL,
                period_end TIMESTAMP NOT NULL,
                total_income DECIMAL(15,2) DEFAULT 0.00,
                total_expenses DECIMAL(15,2) DEFAULT 0.00,
                net_income DECIMAL(15,2) DEFAULT 0.00,
                income_by_category TEXT,
                expenses_by_category TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Create indexes
        conn.execute("CREATE INDEX IF NOT EXISTS idx_transactions_date ON transactions(date)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_transactions_category ON transactions(category)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_child_support_date ON child_support_payments(date)")
        
        # Insert default categories if they don't exist
        self._insert_default_categories(conn)
    
    def _insert_default_categories(self, conn: sqlite3.Connection) -> None:
        """Insert default financial categories."""
        default_categories = [
            # Income Categories
            ("Salary", "Primary employment income", True),
            ("Retirement", "Retirement account contributions", True),
            ("Child Support", "Child support payments received", True),
            ("Other Income", "Other sources of income", True),
            
            # Expense Categories
            ("Housing", "Rent, mortgage, utilities", False),
            ("Food & Dining", "Groceries, restaurants", False),
            ("Transportation", "Gas, public transit, car payments", False),
            ("Insurance", "Life, health, property insurance", False),
            ("Entertainment", "Movies, hobbies, subscriptions", False),
            ("Utilities", "Electricity, gas, water bills", False),
            ("Personal Care", "Haircuts, cosmetics, etc.", False),
            ("Healthcare", "Doctor visits, prescriptions", False),
            ("Debt Payments", "Credit cards, loans", False),
            ("Taxes", "Federal, state, local taxes", False),
            ("Other Expenses", "Other expenses not categorized", False),
        ]
        
        for name, description, is_income in default_categories:
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO financial_categories (name, description, is_income) VALUES (?, ?, ?)",
                    (name, description, is_income)
                )
            except Exception:
                # If insert fails, continue with other categories
                pass
    
    def get_categories(self) -> List[Dict[str, Any]]:
        """Get all financial categories."""
        conn = self._get_connection()
        cursor = conn.execute("""
            SELECT id, name, description, is_income, parent_category 
            FROM financial_categories 
            ORDER BY is_income DESC, name
        """)
        
        categories = []
        for row in cursor.fetchall():
            categories.append({
                "id": row[0],
                "name": row[1],
                "description": row[2],
                "is_income": bool(row[3]),
                "parent_category": row[4]
            })
        
        return categories
    
    def add_transaction(self, transaction: Transaction) -> bool:
        """Add a new financial transaction."""
        conn = self._get_connection()
        
        try:
            cursor = conn.execute("""
                INSERT INTO transactions 
                (date, description, amount, category, subcategory, is_child_support, source, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                transaction.date,
                transaction.description,
                str(transaction.amount),
                transaction.category,
                transaction.subcategory,
                transaction.is_child_support,
                transaction.source,
                transaction.notes
            ))
            
            return True
        except Exception as e:
            print(f"Error adding transaction: {e}")
            return False
    
    def get_transactions(self, start_date: datetime = None, end_date: datetime = None) -> List[Dict[str, Any]]:
        """Get all financial transactions within a date range."""
        conn = self._get_connection()
        
        query = """
            SELECT id, date, description, amount, category, subcategory, is_child_support, source, notes
            FROM transactions 
        """
        
        params = []
        if start_date and end_date:
            query += "WHERE date BETWEEN ? AND ?"
            params.extend([start_date, end_date])
        elif start_date:
            query += "WHERE date >= ?"
            params.append(start_date)
        elif end_date:
            query += "WHERE date <= ?"
            params.append(end_date)
            
        query += " ORDER BY date DESC"
        
        cursor = conn.execute(query, params)
        transactions = []
        
        for row in cursor.fetchall():
            transactions.append({
                "id": row[0],
                "date": row[1],
                "description": row[2],
                "amount": Decimal(row[3]),
                "category": row[4],
                "subcategory": row[5],
                "is_child_support": bool(row[6]),
                "source": row[7],
                "notes": row[8]
            })
        
        return transactions
    
    def get_transaction_by_id(self, transaction_id: int) -> Optional[Dict[str, Any]]:
        """Get a specific transaction by ID."""
        conn = self._get_connection()
        cursor = conn.execute("""
            SELECT id, date, description, amount, category, subcategory, is_child_support, source, notes
            FROM transactions WHERE id = ?
        """, (transaction_id,))
        
        row = cursor.fetchone()
        if row:
            return {
                "id": row[0],
                "date": row[1],
                "description": row[2],
                "amount": Decimal(row[3]),
                "category": row[4],
                "subcategory": row[5],
                "is_child_support": bool(row[6]),
                "source": row[7],
                "notes": row[8]
            }
        return None
    
    def update_transaction(self, transaction_id: int, updated_fields: Dict[str, Any]) -> bool:
        """Update an existing transaction."""
        conn = self._get_connection()
        
        # Build dynamic update query
        set_clause = ", ".join([f"{key} = ?" for key in updated_fields.keys()])
        values = list(updated_fields.values()) + [transaction_id]
        
        try:
            conn.execute(
                f"UPDATE transactions SET {set_clause} WHERE id = ?",
                values
            )
            return True
        except Exception as e:
            print(f"Error updating transaction: {e}")
            return False
    
    def delete_transaction(self, transaction_id: int) -> bool:
        """Delete a transaction."""
        conn = self._get_connection()
        
        try:
            cursor = conn.execute("DELETE FROM transactions WHERE id = ?", (transaction_id,))
            return cursor.rowcount > 0
        except Exception as e:
            print(f"Error deleting transaction: {e}")
            return False
    
    def add_child_support_payment(self, payment: ChildSupportPayment) -> bool:
        """Add a new child support payment."""
        conn = self._get_connection()
        
        try:
            cursor = conn.execute("""
                INSERT INTO child_support_payments 
                (date, amount, payer, recipient, case_number, notes)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                payment.date,
                str(payment.amount),
                payment.payer,
                payment.recipient,
                payment.case_number,
                payment.notes
            ))
            
            return True
        except Exception as e:
            print(f"Error adding child support payment: {e}")
            return False
    
    def get_child_support_payments(self, start_date: datetime = None, end_date: datetime = None) -> List[Dict[str, Any]]:
        """Get all child support payments within a date range."""
        conn = self._get_connection()
        
        query = """
            SELECT id, date, amount, payer, recipient, case_number, notes
            FROM child_support_payments 
        """
        
        params = []
        if start_date and end_date:
            query += "WHERE date BETWEEN ? AND ?"
            params.extend([start_date, end_date])
        elif start_date:
            query += "WHERE date >= ?"
            params.append(start_date)
        elif end_date:
            query += "WHERE date <= ?"
            params.append(end_date)
            
        query += " ORDER BY date DESC"
        
        cursor = conn.execute(query, params)
        payments = []
        
        for row in cursor.fetchall():
            payments.append({
                "id": row[0],
                "date": row[1],
                "amount": Decimal(row[2]),
                "payer": row[3],
                "recipient": row[4],
                "case_number": row[5],
                "notes": row[6]
            })
        
        return payments
    
    def get_financial_summary(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Generate a financial summary for a date range."""
        conn = self._get_connection()
        
        # Get total income and expenses by category
        summary_query = """
            SELECT 
                SUM(CASE WHEN is_income = 1 THEN amount ELSE 0 END) as total_income,
                SUM(CASE WHEN is_income = 0 THEN amount ELSE 0 END) as total_expenses,
                SUM(CASE WHEN is_income = 1 THEN amount ELSE 0 END) - 
                SUM(CASE WHEN is_income = 0 THEN amount ELSE 0 END) as net_income,
                GROUP_CONCAT(CASE WHEN is_income = 1 THEN category || ':' || SUM(amount) ELSE NULL END) as income_by_category,
                GROUP_CONCAT(CASE WHEN is_income = 0 THEN category || ':' || SUM(amount) ELSE NULL END) as expenses_by_category
            FROM transactions t
            JOIN financial_categories c ON t.category = c.name
            WHERE date BETWEEN ? AND ?
        """
        
        cursor = conn.execute(summary_query, (start_date, end_date))
        result = cursor.fetchone()
        
        # Parse category totals
        income_by_category = {}
        expenses_by_category = {}
        
        if result[2] is not None:  # net_income
            income_total = Decimal(str(result[0])) if result[0] is not None else Decimal("0.00")
            expense_total = Decimal(str(result[1])) if result[1] is not None else Decimal("0.00")
            
            # Parse income categories
            if result[3]:
                for item in result[3].split(','):
                    if ':' in item:
                        category, amount = item.split(':', 1)
                        income_by_category[category] = Decimal(amount)
            
            # Parse expense categories  
            if result[4]:
                for item in result[4].split(','):
                    if ':' in item:
                        category, amount = item.split(':', 1)
                        expenses_by_category[category] = Decimal(amount)
        else:
            income_total = Decimal("0.00")
            expense_total = Decimal("0.00")
        
        return {
            "period_start": start_date,
            "period_end": end_date,
            "total_income": income_total,
            "total_expenses": expense_total,
            "net_income": income_total - expense_total,
            "income_by_category": income_by_category,
            "expenses_by_category": expenses_by_category
        }