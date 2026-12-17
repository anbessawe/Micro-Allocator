"""Financial tracker services with Decimal-safe accounting and reporting."""

from __future__ import annotations

import calendar
import csv
import io
from collections import defaultdict
from datetime import datetime, time, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import (
    ChildSupportPayment,
    FinancialCategory,
    RecurringEntry,
    Transaction,
)
from api.schemas import (
    ChildSupportCreate,
    RecurringEntryCreate,
    RecurringEntryUpdate,
    TransactionCreate,
)

ZERO = Decimal("0.00")
PCT = Decimal("0.01")


def _normalize_dt(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _decimal_sum(values: List[Decimal]) -> Decimal:
    total = ZERO
    for value in values:
        total += value
    return total


def _percent(part: Decimal, total: Decimal) -> Decimal:
    if total <= ZERO:
        return ZERO
    return ((part / total) * Decimal("100")).quantize(PCT, rounding=ROUND_HALF_UP)


def list_categories(db: Session) -> List[FinancialCategory]:
    return list(
        db.scalars(
            select(FinancialCategory).order_by(
                FinancialCategory.is_income.desc(), FinancialCategory.name
            )
        ).all()
    )


def _category_exists(db: Session, name: str) -> bool:
    return (
        db.scalars(
            select(FinancialCategory.id).where(FinancialCategory.name == name)
        ).first()
        is not None
    )


def _category_is_income(db: Session, name: str) -> Optional[bool]:
    return db.scalars(
        select(FinancialCategory.is_income).where(FinancialCategory.name == name)
    ).first()


def create_transaction(db: Session, payload: TransactionCreate) -> Transaction:
    description = payload.description.strip()
    category = payload.category.strip()
    if not description:
        raise ValueError("Description must not be empty")
    if not category:
        raise ValueError("Category must not be empty")
    is_income = _category_is_income(db, category)
    if is_income is None:
        raise ValueError(f"Unknown category: {category}")
    amount = money(parse_decimal(payload.amount, field="amount"), field="amount")
    if amount == ZERO:
        raise ValueError("Transaction amount must not be zero")
    if is_income and amount < ZERO:
        raise ValueError("Income transactions must have a positive amount")
    if not is_income and amount > ZERO:
        raise ValueError("Payment transactions must have a negative amount")

    transaction = Transaction(
        date=_normalize_dt(payload.date),
        description=description,
        amount=amount,
        category=category,
        subcategory=payload.subcategory.strip(),
        is_child_support=bool(
        payload.is_child_support or category == "Child Support"
    ),
        source=payload.source.strip() or "Manual",
        notes=payload.notes.strip(),
    )
    db.add(transaction)
    db.commit()
    db.refresh(transaction)
    return transaction


def list_transactions(
    db: Session,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    category: Optional[str] = None,
) -> List[Transaction]:
    stmt = select(Transaction)
    if start is not None:
        stmt = stmt.where(Transaction.date >= _normalize_dt(start))
    if end is not None:
        stmt = stmt.where(Transaction.date <= _normalize_dt(end))
    if category:
        stmt = stmt.where(Transaction.category == category)
    stmt = stmt.order_by(Transaction.date.desc(), Transaction.id.desc())
    return list(db.scalars(stmt).all())


def delete_transaction(db: Session, transaction_id: int) -> bool:
    transaction = db.get(Transaction, transaction_id)
    if transaction is None:
        return False
    db.delete(transaction)
    db.commit()
    return True


def list_child_support_payments(
    db: Session,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
) -> List[ChildSupportPayment]:
    stmt = select(ChildSupportPayment)
    if start is not None:
        stmt = stmt.where(ChildSupportPayment.date >= _normalize_dt(start))
    if end is not None:
        stmt = stmt.where(ChildSupportPayment.date <= _normalize_dt(end))
    stmt = stmt.order_by(
        ChildSupportPayment.date.desc(), ChildSupportPayment.id.desc()
    )
    return list(db.scalars(stmt).all())


def create_child_support_payment(
    db: Session, payload: ChildSupportCreate
) -> ChildSupportPayment:
    amount = money(parse_decimal(payload.amount, field="amount"), field="amount")
    if amount <= ZERO:
        raise ValueError("Child support amount must be positive")
    if not _category_exists(db, "Child Support"):
        raise ValueError("Child Support category is missing from the database")
    payment_date = _normalize_dt(payload.date)
    payer = payload.payer.strip()
    recipient = payload.recipient.strip()
    payment = ChildSupportPayment(
        date=payment_date,
        amount=amount,
        payer=payer,
        recipient=recipient,
        case_number=payload.case_number.strip(),
        notes=payload.notes.strip(),
    )
    try:
        db.add(payment)
        db.flush()
        db.add(
            Transaction(
                date=payment_date,
                description=(
                    f"Child support payment to {recipient}"
                    if recipient
                    else "Child support payment"
                ),
                amount=-amount,
                category="Child Support",
                subcategory="",
                is_child_support=True,
                source="Child Support",
                notes=payload.notes.strip(),
            )
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(payment)
    return payment


def _child_support_impact(
    db: Session,
    start: datetime,
    end: datetime,
    transactions: List[Transaction],
) -> Dict[str, Any]:
    payments = list_child_support_payments(db, start, end)
    flagged = [
        transaction
        for transaction in transactions
        if transaction.is_child_support and parse_decimal(transaction.amount) < ZERO
    ]
    total_income = _decimal_sum(
        [
            parse_decimal(tx.amount)
            for tx in transactions
            if parse_decimal(tx.amount) > ZERO
        ]
    )
    total_child_support = _decimal_sum(
        [-parse_decimal(tx.amount) for tx in flagged]
    )
    return {
        "total_child_support_paid": money(total_child_support),
        "child_support_percentage_of_income": _percent(
            total_child_support, total_income
        ),
        "number_of_child_support_payments": len(payments),
        "child_support_payments": payments,
    }


def _health_score(total_income: Decimal, total_expenses: Decimal) -> int:
    if total_income <= ZERO:
        return 0
    spending_ratio = (total_expenses / total_income) * Decimal("100")
    score = Decimal("100") - spending_ratio
    if score < ZERO:
        return 0
    if score > Decimal("100"):
        return 100
    return int(score.to_integral_value(rounding=ROUND_HALF_UP))


def get_tracker_summary(
    db: Session, start: datetime, end: datetime
) -> Dict[str, Any]:
    transactions = list_transactions(db, start, end)
    income_by_category: Dict[str, Decimal] = defaultdict(lambda: ZERO)
    expenses_by_category: Dict[str, Decimal] = defaultdict(lambda: ZERO)
    total_income = ZERO
    total_expenses = ZERO

    for transaction in transactions:
        amount = parse_decimal(transaction.amount, field="transactions.amount")
        if amount > ZERO:
            total_income += amount
            income_by_category[transaction.category] += amount
        elif amount < ZERO:
            expense = -amount
            total_expenses += expense
            expenses_by_category[transaction.category] += expense

    total_income = money(total_income)
    total_expenses = money(total_expenses)
    net_income = money(total_income - total_expenses)
    savings_rate = _percent(net_income, total_income)
    income_percentages = {
        category: _percent(amount, total_income)
        for category, amount in income_by_category.items()
    }
    expense_percentages = {
        category: _percent(amount, total_expenses)
        for category, amount in expenses_by_category.items()
    }

    return {
        "period_start": start,
        "period_end": end,
        "total_income": total_income,
        "total_expenses": total_expenses,
        "net_income": net_income,
        "savings_rate": savings_rate,
        "health_score": _health_score(total_income, total_expenses),
        "income_by_category": dict(income_by_category),
        "expenses_by_category": dict(expenses_by_category),
        "income_percentages": income_percentages,
        "expense_percentages": expense_percentages,
        "child_support": _child_support_impact(db, start, end, transactions),
    }


def monthly_report(db: Session, year: int, month: int) -> Dict[str, Any]:
    if not isinstance(year, int) or year < 1900 or year > 2200:
        raise ValueError("Year must be between 1900 and 2200")
    if not isinstance(month, int) or month < 1 or month > 12:
        raise ValueError("Month must be between 1 and 12")
    last_day = calendar.monthrange(year, month)[1]
    start = datetime(year, month, 1, 0, 0, 0)
    end = datetime(year, month, last_day, 23, 59, 59, 999999)
    summary = get_tracker_summary(db, start, end)
    return {
        "report_period": f"{year:04d}-{month:02d}",
        "total_income": summary["total_income"],
        "total_expenses": summary["total_expenses"],
        "net_income": summary["net_income"],
        "savings_rate": summary["savings_rate"],
        "health_score": summary["health_score"],
        "income_by_category": summary["income_by_category"],
        "expenses_by_category": summary["expenses_by_category"],
        "income_percentages": summary["income_percentages"],
        "expense_percentages": summary["expense_percentages"],
        "child_support_analysis": summary["child_support"],
    }


def transactions_csv(
    db: Session, start: Optional[datetime] = None, end: Optional[datetime] = None
) -> str:
    transactions = list_transactions(db, start, end)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "id",
            "date",
            "description",
            "amount",
            "category",
            "subcategory",
            "is_child_support",
            "source",
            "notes",
        ]
    )
    for tx in transactions:
        writer.writerow(
            [
                tx.id,
                tx.date.isoformat(),
                tx.description,
                format(parse_decimal(tx.amount), "f"),
                tx.category,
                tx.subcategory,
                "true" if tx.is_child_support else "false",
                tx.source,
                tx.notes,
            ]
        )
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# Recurring income / payment schedules
# ---------------------------------------------------------------------------


def _validate_recurring_category(db: Session, kind: str, category: str) -> None:
    is_income = _category_is_income(db, category)
    if is_income is None:
        raise ValueError(f"Unknown category: {category}")
    expected_income = kind == "income"
    if bool(is_income) != expected_income:
        label = "income" if expected_income else "payment"
        raise ValueError(f"Category {category} is not a valid {label} category")


def list_recurring_entries(
    db: Session, kind: Optional[str] = None
) -> List[RecurringEntry]:
    if kind is not None and kind not in ("income", "payment"):
        raise ValueError("Recurring kind must be 'income' or 'payment'")
    stmt = select(RecurringEntry)
    if kind is not None:
        stmt = stmt.where(RecurringEntry.kind == kind)
    stmt = stmt.order_by(
        RecurringEntry.kind,
        RecurringEntry.start_date,
        RecurringEntry.id,
    )
    return list(db.scalars(stmt).all())


def create_recurring_entry(
    db: Session, payload: RecurringEntryCreate
) -> RecurringEntry:
    description = payload.description.strip()
    category = payload.category.strip()
    if not description:
        raise ValueError("Description must not be empty")
    if not category:
        raise ValueError("Category must not be empty")
    _validate_recurring_category(db, payload.kind, category)
    amount = money(parse_decimal(payload.amount, field="amount"), field="amount")
    if amount <= ZERO:
        raise ValueError("Recurring amount must be positive")
    entry = RecurringEntry(
        kind=payload.kind,
        description=description,
        category=category,
        amount=amount,
        start_date=datetime.combine(payload.start_date, time.min),
        duration_months=int(payload.duration_months),
        notes=payload.notes.strip(),
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry


def update_recurring_entry(
    db: Session, entry_id: int, payload: RecurringEntryUpdate
) -> Optional[RecurringEntry]:
    entry = db.get(RecurringEntry, entry_id)
    if entry is None:
        return None
    data = payload.model_dump(exclude_unset=True)
    new_kind = data.get("kind") if data.get("kind") is not None else entry.kind
    new_category = (
        data.get("category") if data.get("category") is not None else entry.category
    )
    if "category" in data and data["category"] is not None:
        new_category = data["category"].strip()
    _validate_recurring_category(db, str(new_kind), str(new_category))

    if data.get("kind") is not None:
        entry.kind = str(new_kind)
    if data.get("description") is not None:
        description = data["description"].strip()
        if not description:
            raise ValueError("Description must not be empty")
        entry.description = description
    if data.get("category") is not None:
        entry.category = str(new_category)
    if data.get("amount") is not None:
        entry.amount = money(
            parse_decimal(data["amount"], field="amount"), field="amount"
        )
    if data.get("start_date") is not None:
        entry.start_date = datetime.combine(data["start_date"], time.min)
    if data.get("duration_months") is not None:
        entry.duration_months = int(data["duration_months"])
    if data.get("notes") is not None:
        entry.notes = data["notes"].strip()
    db.commit()
    db.refresh(entry)
    return entry


def delete_recurring_entry(db: Session, entry_id: int) -> bool:
    entry = db.get(RecurringEntry, entry_id)
    if entry is None:
        return False
    db.delete(entry)
    db.commit()
    return True
