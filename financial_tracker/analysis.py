"""
Financial analysis and reporting module.
"""

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Dict, List, Any, Optional
from collections import defaultdict

from financial_tracker.models import Transaction, ChildSupportPayment
from financial_tracker.db import FinancialDB


class FinancialAnalyzer:
    """Analyzes financial data and generates reports."""
    
    def __init__(self, db: FinancialDB):
        self.db = db
    
    def analyze_spending_by_category(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Analyze spending by category for a date range."""
        transactions = self.db.get_transactions(start_date, end_date)
        
        # Group by category and calculate totals
        category_totals = defaultdict(Decimal)
        income_categories = defaultdict(Decimal)
        expense_categories = defaultdict(Decimal)
        
        for transaction in transactions:
            if transaction["is_child_support"]:
                # Child support is income
                category_totals["Child Support"] += transaction["amount"]
                income_categories["Child Support"] += transaction["amount"]
            else:
                # Regular transactions
                if transaction["amount"] > 0:  # Income transaction
                    category_totals[transaction["category"]] += transaction["amount"]
                    income_categories[transaction["category"]] += transaction["amount"]
                else:  # Expense transaction
                    category_totals[transaction["category"]] += abs(transaction["amount"])
                    expense_categories[transaction["category"]] += abs(transaction["amount"])
        
        # Calculate percentages
        total_income = sum(income_categories.values())
        total_expenses = sum(expense_categories.values())
        
        income_percentages = {
            category: (amount / total_income * 100) if total_income > 0 else 0
            for category, amount in income_categories.items()
        }
        
        expense_percentages = {
            category: (amount / total_expenses * 100) if total_expenses > 0 else 0
            for category, amount in expense_categories.items()
        }
        
        return {
            "period_start": start_date,
            "period_end": end_date,
            "total_income": total_income,
            "total_expenses": total_expenses,
            "net_income": total_income - total_expenses,
            "income_by_category": income_categories,
            "expenses_by_category": expense_categories,
            "income_percentages": income_percentages,
            "expense_percentages": expense_percentages,
            "category_totals": dict(category_totals)
        }
    
    def analyze_child_support_impact(self, start_date: datetime, end_date: datetime) -> Dict[str, Any]:
        """Analyze the impact of child support on financials."""
        child_support_payments = self.db.get_child_support_payments(start_date, end_date)
        
        total_child_support = sum(payment["amount"] for payment in child_support_payments)
        
        # Get all transactions to calculate impact
        all_transactions = self.db.get_transactions(start_date, end_date)
        
        # Calculate how much goes to child support vs other categories
        child_support_transactions = [
            t for t in all_transactions 
            if t["is_child_support"] and t["amount"] > 0
        ]
        
        income_by_category = defaultdict(Decimal)
        total_income = Decimal("0.00")
        
        for transaction in all_transactions:
            if transaction["amount"] > 0:  # Income
                total_income += transaction["amount"]
                if not transaction["is_child_support"]:
                    income_by_category[transaction["category"]] += transaction["amount"]
                else:
                    income_by_category["Child Support"] += transaction["amount"]
        
        # Calculate percentages
        child_support_percentage = (
            (total_child_support / total_income * 100) if total_income > 0 else 0
        )
        
        return {
            "period_start": start_date,
            "period_end": end_date,
            "total_child_support_received": total_child_support,
            "child_support_percentage_of_income": child_support_percentage,
            "number_of_child_support_payments": len(child_support_payments),
            "child_support_payments": child_support_payments,
            "income_by_category": dict(income_by_category)
        }
    
    def generate_monthly_budget_report(self, year: int, month: int) -> Dict[str, Any]:
        """Generate a monthly budget report."""
        start_date = datetime(year, month, 1)
        
        # Get end date (last day of the month)
        if month == 12:
            end_date = datetime(year + 1, 1, 1)
        else:
            end_date = datetime(year, month + 1, 1)
        
        # Subtract one day to get last day of current month
        end_date = end_date - timedelta(days=1)
        
        # Get financial summary for the period
        summary = self.db.get_financial_summary(start_date, end_date)
        
        # Get child support analysis
        child_support_analysis = self.analyze_child_support_impact(start_date, end_date)
        
        return {
            "report_period": f"{start_date.strftime('%Y-%m')}",
            "total_income": summary["total_income"],
            "total_expenses": summary["total_expenses"],
            "net_income": summary["net_income"],
            "income_by_category": summary["income_by_category"],
            "expenses_by_category": summary["expenses_by_category"],
            "child_support_analysis": child_support_analysis,
            "financial_health_score": self._calculate_financial_health_score(
                summary["total_income"], 
                summary["total_expenses"],
                child_support_analysis["total_child_support_received"]
            )
        }
    
    def _calculate_financial_health_score(self, total_income: Decimal, 
                                        total_expenses: Decimal, 
                                        child_support: Decimal) -> int:
        """Calculate a financial health score (0-100)."""
        if total_income <= 0:
            return 0
            
        # Base calculation: percentage of income spent on expenses
        spending_ratio = (total_expenses / total_income) * 100
        
        # Adjust for child support (which is positive income)
        adjusted_income = total_income + child_support
        adjusted_spending_ratio = (total_expenses / adjusted_income) * 100
        
        # Simple scoring algorithm (lower spending ratio = better score)
        score = max(0, min(100, 100 - adjusted_spending_ratio))
        
        return int(score)