"""
Financial data models for the comprehensive financial tracker.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Optional, List


@dataclass
class FinancialCategory:
    """Represents a financial category for classification."""
    
    name: str
    description: str
    is_income: bool = False
    parent_category: Optional[str] = None


@dataclass 
class Transaction:
    """Represents a financial transaction."""
    
    id: Optional[str] = None
    date: datetime = None
    description: str = ""
    amount: Decimal = Decimal("0.00")
    category: str = "Uncategorized"
    subcategory: str = ""
    is_child_support: bool = False
    source: str = "Manual"
    notes: str = ""
    
    def __post_init__(self):
        if self.date is None:
            self.date = datetime.now()


@dataclass
class FinancialSummary:
    """Represents a financial summary for reporting."""
    
    period_start: datetime
    period_end: datetime
    total_income: Decimal = Decimal("0.00")
    total_expenses: Decimal = Decimal("0.00")
    net_income: Decimal = Decimal("0.00")
    income_by_category: dict = None
    expenses_by_category: dict = None
    
    def __post_init__(self):
        if self.income_by_category is None:
            self.income_by_category = {}
        if self.expenses_by_category is None:
            self.expenses_by_category = {}


@dataclass
class ChildSupportPayment:
    """Represents a child support payment."""
    
    id: Optional[str] = None
    date: datetime = None
    amount: Decimal = Decimal("0.00")
    payer: str = ""
    recipient: str = ""
    case_number: str = ""
    notes: str = ""
    
    def __post_init__(self):
        if self.date is None:
            self.date = datetime.now()