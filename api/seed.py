"""Seed defaults for ledger state and financial tracker categories."""

from __future__ import annotations

from sqlalchemy.orm import Session

from api.models import FinancialCategory, KVState


DEFAULT_STATE = {
    "virtual_cap": "0.00",
    "paused": "false",
    "regime": "BULL",
    "tax_sgov_basis": "0.00",
    "trading_mode": "paper",
}

# Child support is modeled as an outgoing payment, grouped with other
# household outflows such as mortgage.
DEFAULT_CATEGORIES = [
    ("Salary", "Primary employment income", True),
    ("Retirement", "Retirement account contributions", True),
    ("Bonus", "Annual or performance bonuses", True),
    ("Freelance / Contract", "Contract and gig work income", True),
    ("Rental Income", "Rent collected from properties", True),
    ("Dividends & Interest", "Portfolio dividends and interest", True),
    ("Side Business", "Small business or side hustle income", True),
    ("Gifts & Inheritance", "Gifts received and inheritance", True),
    ("Other Income", "Other sources of income", True),
    ("Housing", "Rent and utilities", False),
    ("Mortgage", "Mortgage payments", False),
    ("Child Support", "Child support payments made", False),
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
    # Permanently seeded catch-all: the delete-with-replacement flow moves
    # rows here when no explicit replacement is chosen (idempotent).
    ("Uncategorized", "Rows that haven't been categorized yet", False),
]


def seed_defaults(db: Session) -> None:
    """Insert missing defaults and migrate the child-support classification."""
    existing_keys = {row.key for row in db.query(KVState.key).all()}
    for key, value in DEFAULT_STATE.items():
        if key not in existing_keys:
            db.add(KVState(key=key, value=value))

    categories_by_name = {
        row.name: row for row in db.query(FinancialCategory).all()
    }
    for name, description, is_income in DEFAULT_CATEGORIES:
        existing = categories_by_name.get(name)
        if existing is None:
            db.add(
                FinancialCategory(
                    name=name, description=description, is_income=is_income
                )
            )
        else:
            # Keep names/descriptions current; child support is now a payment.
            existing.description = description
            existing.is_income = is_income
