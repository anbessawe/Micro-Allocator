"""Financial tracker services with Decimal-safe accounting and reporting."""

from __future__ import annotations

import calendar
import csv
import io
from collections import defaultdict
from datetime import date, datetime, time, UTC
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import (
    Account,
    FinancialCategory,
    IncomeSource,
    MerchantRule,
    RecurringEntry,
    Transaction,
)
from api.schemas import (
    CategoryCreate,
    RecurringEntryCreate,
    RecurringEntryUpdate,
    TransactionCreate,
    TransactionUpdate,
)

from api.services import incomes as incomes_service
from api.services import category_policy as policy_module
from api.pipeline import classify as pipeline_classify

ZERO = Decimal("0.00")
PCT = Decimal("0.01")
CENT = Decimal("0.01")

#: Defaults for the recurring-pattern suggestion endpoint (the router
#: validates the request bounds: ``months`` 1..24, ``min_occurrences`` 2..12).
RECURRING_SUGGESTION_DEFAULT_MONTHS = 6
RECURRING_SUGGESTION_DEFAULT_MIN_OCCURRENCES = 3
#: Hard cap on returned suggestions, most frequent patterns first.
RECURRING_SUGGESTION_MAX_SUGGESTIONS = 20

#: Catch-all category the delete-with-replacement flow moves rows into when
#: no explicit replacement is given (permanently seeded in ``api/seed.py``;
#: recreated on demand if it was itself deleted).
UNCATEGORIZED_NAME = "Uncategorized"


class CategoryConflictError(ValueError):
    """Raised when a category name collides with an existing one.

    The collision check trims, collapses internal whitespace and
    lowercases both sides, so ``"  food   &  dining "`` conflicts with
    ``"Food & Dining"``.
    """


def _collapse_whitespace(value: str) -> str:
    """Collapse internal whitespace runs to single spaces and strip ends."""
    return " ".join(value.strip().split())


def _category_name_key(name: str) -> str:
    """Trim/collapse/lowercase a category name for duplicate detection."""
    return _collapse_whitespace(name).lower()


def create_category(db: Session, payload: CategoryCreate) -> FinancialCategory:
    """Create a new financial category (used by the import mapping panel).

    The name is trimmed with collapsed internal whitespace; a blank name is
    a ``ValueError``. A duplicate against an existing category under the
    trimmed/collapsed/lowercased equality raises ``CategoryConflictError``
    (mapped to 409 by the router). Otherwise the category is inserted and
    this function commits it itself (like every other mutator service).
    """
    name = _collapse_whitespace(payload.name)
    if not name:
        raise ValueError("Category name must not be empty")
    name_key = _category_name_key(name)
    for existing in db.scalars(select(FinancialCategory)).all():
        if _category_name_key(existing.name) == name_key:
            raise CategoryConflictError(
                f"A category named '{existing.name}' already exists"
            )
    category = FinancialCategory(
        name=name,
        description=payload.description.strip(),
        is_income=bool(payload.is_income),
        is_transfer=bool(payload.is_transfer),
        sign_agnostic=bool(payload.sign_agnostic),
        # §12.7zo: explicit bucket wins; otherwise derive it from the sign
        # classes (income → deposit, payment/transfer → payment) so the
        # import mapping panel's create flow keeps working untouched.
        bucket=payload.bucket
        or ("deposit" if payload.is_income else "payment"),
    )
    db.add(category)
    db.commit()
    db.refresh(category)
    return category


def _normalize_dt(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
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
    """Every category, purely alphabetical (§12.7x).

    The income-first grouping this used to apply made the import
    grid's Category Selects read non-alphabetically (income categories
    always on top); the user asked for one alphabetical list, so the
    sign class no longer orders the list — the Selects group by sign
    themselves where it matters (``signCompatibleNames``).
    """
    return list(
        db.scalars(
            select(FinancialCategory).order_by(
                func.lower(FinancialCategory.name), FinancialCategory.name
            )
        ).all()
    )


def count_category_usages(db: Session) -> Dict[str, int]:
    """Exact-name row counts summed across transactions, rules and schedules.

    Categories are exact-name strings everywhere (no trimming or
    whitespace-collapsing), so the three tables' ``category`` columns are
    counted as-is and summed per name.
    """
    counts: Dict[str, int] = {}
    for model in (Transaction, MerchantRule, RecurringEntry):
        column = model.category
        for name, count in db.execute(
            select(column, func.count(column)).group_by(column)
        ).all():
            counts[str(name)] = counts.get(str(name), 0) + int(count)
    return counts


def category_usage_counts(db: Session) -> List[Dict[str, Any]]:
    """``list_categories`` ordering plus a per-category ``usage_count``.

    Each entry is ``{"category": FinancialCategory, "usage_count": int}``;
    names with no rows anywhere report 0.
    """
    usages = count_category_usages(db)
    return [
        {"category": category, "usage_count": usages.get(category.name, 0)}
        for category in list_categories(db)
    ]


def delete_category(
    db: Session, category_id: int, replacement: Optional[str] = None
) -> Tuple[bool, int, str]:
    """Delete a category, moving its rows to the replacement target.

    Returns ``(deleted, moved, replacement_name)`` — ``deleted`` is false
    for an unknown id. The target name is the trimmed replacement or
    :data:`UNCATEGORIZED_NAME`; when no category has that exact name one is
    created inheriting the DELETED category's ``is_income`` (so the moved
    rows stay sign-compatible) and flushed inside the transaction. Both
    rejections run BEFORE any replacement category is created, so a failed
    validation never leaves a new row behind. A replacement that is the
    deleted category itself, or a different existing category under the
    trimmed/collapsed/lowercased equality, is a ``ValueError`` (the router
    maps it to 400). Rows on
    ``Transaction``/``MerchantRule``/``RecurringEntry`` whose ``category``
    equals the deleted name EXACTLY are re-pointed at the target.
    """
    category = db.get(FinancialCategory, category_id)
    if category is None:
        return (False, 0, "")

    replacement_name = (
        _collapse_whitespace(replacement) if replacement else UNCATEGORIZED_NAME
    )

    replacement_category: Optional[FinancialCategory] = db.scalars(
        select(FinancialCategory).where(
            FinancialCategory.name == replacement_name
        )
    ).first()
    if replacement_category is not None and replacement_category.id == category.id:
        raise ValueError("Replacement category must not be the category being deleted")
    if _category_name_key(replacement_name) == _category_name_key(category.name):
        # A different category under the trimmed/collapsed/lowercased
        # equality — e.g. "food & DINING" against the deleted "Food & Dining".
        raise ValueError(
            f"Another category named '{replacement_name}' already exists"
        )

    if replacement_category is None:
        replacement_category = FinancialCategory(
            name=replacement_name,
            description="Rows that haven't been categorized yet",
            is_income=category.is_income,
            # S2: a transfer category's replacement target inherits the
            # third sign class so the moved rows stay sign-compatible.
            is_transfer=category.is_transfer,
            # §12.7c: same inheritance for the sign-mismatch sink.
            sign_agnostic=category.sign_agnostic,
        )
        db.add(replacement_category)
        # Flush so the target name exists before rows move onto it.
        db.flush()

    target = replacement_name
    moved = 0
    for model in (Transaction, MerchantRule, RecurringEntry):
        rows = list(db.scalars(select(model).where(model.category == category.name)))
        for row in rows:
            row.category = target
            moved += 1

    db.delete(category)
    db.commit()
    return (True, moved, target)


def _category_exists(db: Session, name: str) -> bool:
    return (
        db.scalars(
            select(FinancialCategory.id).where(FinancialCategory.name == name)
        ).first()
        is not None
    )


#: §12.7zxp (the category-policy spec, slice A): the scattered
#: ``is_income``/``is_transfer``/``sign_agnostic`` queries collapse into
#: ONE policy lookup — :func:`api.services.category_policy.policy_lookup`
#: (``None`` still signals the unknown-category path). The legacy
#: ``_transfer_categories`` helper stays a thin alias of the policy
#: module's ``transfer_names``.
def _transfer_categories(db: Session) -> frozenset:
    """The names of every ``is_transfer`` category (S2 third sign class).

    One query per call: the summary/report aggregations exclude these
    names from their income/expense buckets (D2 — transfers are
    inter-account moves, never income or expenses).
    """
    return policy_module.transfer_names(db)


def create_transaction(db: Session, payload: TransactionCreate) -> Transaction:
    description = payload.description.strip()
    category = payload.category.strip()
    if not description:
        raise ValueError("Description must not be empty")
    if not category:
        raise ValueError("Category must not be empty")
    # §12.7zxp: the policy lookup replaces the three flag queries — the
    # ``None`` keeps the unknown-category 400 path, ``accepts_either_sign``
    # the transfer/sign-agnostic exemption (S2 / §12.7c).
    policy = policy_module.policy_lookup(db, category)
    if policy is None:
        raise ValueError(f"Unknown category: {category}")
    amount = money(parse_decimal(payload.amount, field="amount"), field="amount")
    if amount == ZERO:
        raise ValueError("Transaction amount must not be zero")
    if not policy.accepts_either_sign:
        if policy.accepts_allocations and amount < ZERO:
            raise ValueError("Income transactions must have a positive amount")
        if not policy.accepts_allocations and amount > ZERO:
            raise ValueError("Payment transactions must have a negative amount")

    # S4 (§5.1/R1): validate the source/allocation wiring before writing.
    if payload.source_id is not None and db.get(IncomeSource, payload.source_id) is None:
        raise ValueError(f"Unknown income source: {payload.source_id}")
    allocation_entries = validate_payload_allocations(
        db,
        category,
        amount,
        [(entry.allocation, entry.amount) for entry in payload.allocations],
    )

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
        account_id=payload.account_id,
        source_id=payload.source_id,
        bucket=payload.bucket,
    )
    db.add(transaction)
    db.flush()
    if allocation_entries:
        incomes_service.replace_allocations(db, transaction, allocation_entries)
    db.commit()
    db.refresh(transaction)
    return transaction


def update_transaction(db: Session, transaction_id: int, payload: TransactionUpdate) -> Optional[Transaction]:
    """Edit one transaction in place; ``None`` when the row is missing.

    Mirrors :func:`create_transaction`'s validation: description/category
    must be non-empty, the category must exist, the amount must be
    non-zero, and the sign must match the category's sign class unless
    the category is transfer or sign-agnostic (S2 / §12.7c). Returns
    ``None`` for an unknown id — the router turns that into 404.
    """
    transaction = db.get(Transaction, transaction_id)
    if transaction is None:
        return None
    description = payload.description.strip()
    category = payload.category.strip()
    if not description:
        raise ValueError("Description must not be empty")
    if not category:
        raise ValueError("Category must not be empty")
    # §12.7zxp: the policy lookup — same contract as create_transaction.
    policy = policy_module.policy_lookup(db, category)
    if policy is None:
        raise ValueError(f"Unknown category: {category}")
    amount = money(parse_decimal(payload.amount, field="amount"), field="amount")
    if amount == ZERO:
        raise ValueError("Transaction amount must not be zero")
    if not policy.accepts_either_sign:
        if policy.accepts_allocations and amount < ZERO:
            raise ValueError("Income transactions must have a positive amount")
        if not policy.accepts_allocations and amount > ZERO:
            raise ValueError("Payment transactions must have a negative amount")

    # S4 (§5.1/R1): validate the source binding before writing. A source
    # is only meaningful on income rows; NULL clears the binding.
    if payload.source_id is not None and db.get(IncomeSource, payload.source_id) is None:
        raise ValueError(f"Unknown income source: {payload.source_id}")
    if payload.account_id is not None and db.get(Account, payload.account_id) is None:
        raise ValueError(f"Unknown account: {payload.account_id}")

    transaction.date = _normalize_dt(payload.date)
    transaction.description = description
    transaction.amount = amount
    transaction.category = category
    transaction.subcategory = payload.subcategory.strip()
    transaction.is_child_support = bool(payload.is_child_support or category == "Child Support")
    transaction.source = payload.source.strip() or "Manual"
    transaction.notes = payload.notes.strip()
    transaction.account_id = payload.account_id
    transaction.source_id = payload.source_id
    transaction.bucket = payload.bucket
    # §12.7zvv: the account binding change re-stamps the row's
    # financial-institution FK (the bound account's institution) — the
    # grid's Financial-institution column never disagrees with Account.
    if payload.account_id is not None:
        account_row = db.get(Account, payload.account_id)
        if account_row is not None:
            transaction.financial_institution_id = account_row.financial_institution_id
    # §12.7zvv: the last-edit timestamp (the grid's Audit column —
    # "Imported … · edited …").
    transaction.updated_at = datetime.now(UTC)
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


def destination_map(
    db: Session, transactions: List[Transaction]
) -> Dict[int, str]:
    """§12.7zzz14: each transaction's WORLD — the tab-membership label.

    The backend's ONE home for the destination derivation: every row's
    ``transfer_pair_id``/``bucket``/bound-account state resolves through
    :func:`api.pipeline.classify.world_for` (the structural-first
    precedence table), so the grid's view tabs, tallies and filters read
    ONE server-computed string instead of re-deriving client-side.

    Two queries total regardless of the row count: the transfer-category
    names (the pre-pairing gate's membership test) and the bound accounts
    (the kind branch). A row whose account is missing from the accounts
    table (a stale FK) degrades to ``account=None`` — the derivation
    treats it as unbound, never a crash.
    """
    if not transactions:
        return {}
    transfers = policy_module.transfer_names(db)
    account_ids = {
        row.account_id
        for row in transactions
        if row.account_id is not None
    }
    accounts_by_id: Dict[int, Account] = {}
    if account_ids:
        for account in db.scalars(
            select(Account).where(Account.id.in_(account_ids))
        ).all():
            accounts_by_id[account.id] = account
    worlds: Dict[int, str] = {}
    for row in transactions:
        worlds[row.id] = pipeline_classify.world_for(
            row.category,
            row.amount,
            row.bucket,
            accounts_by_id.get(row.account_id) if row.account_id else None,
            transfers,
            paired=row.transfer_pair_id is not None,
        )
    return worlds


def delete_transaction(db: Session, transaction_id: int) -> bool:
    transaction = db.get(Transaction, transaction_id)
    if transaction is None:
        return False
    # S4 (§5.1/R1): allocation rows die with their transaction.
    incomes_service.delete_allocations_for_transaction(db, transaction.id)
    db.delete(transaction)
    db.commit()
    return True


def recategorize_transactions(
    db: Session,
    source_category: str,
    target_category: str,
    description_contains: Optional[str] = None,
) -> int:
    """Move transactions in one category to another; returns the count.

    Used when the import walkthrough mis-files rows (e.g. the NFCU card
    payment landing in Other Expenses instead of Transfers): the fix is a
    bulk re-tag, not a re-import. The target must exist; the row keeps its
    amount/sign (transfer and sign-agnostic categories accept either), so
    only the category changes. A no-op returns 0 without touching the DB.

    ``description_contains`` (case-insensitive substring) narrows the move
    to matching rows — the walkthrough's per-description fixes
    (``CHESTNUT PLACE`` → Mortgage) run without touching the rest of the
    category. ``None``/blank moves the whole category.
    """
    source = source_category.strip()
    target = target_category.strip()
    if not source or not target:
        raise ValueError("Both categories must be non-empty")
    if target not in _category_names(db):
        raise ValueError(f"Unknown category: {target}")
    if source == target:
        return 0
    stmt = select(Transaction).where(Transaction.category == source)
    needle = (description_contains or "").strip().lower()
    if needle:
        stmt = stmt.where(func.lower(Transaction.description).contains(needle))
    transactions = db.scalars(stmt).all()
    for transaction in transactions:
        transaction.category = target
    db.commit()
    return len(transactions)


def _category_names(db: Session) -> set[str]:
    """Every seeded/known category name (one set for validation)."""
    return set(
        db.scalars(select(FinancialCategory.name)).all()
    )


def validate_allocations(
    db: Session,
    transaction: Transaction,
    entries: List[Tuple[str, Decimal]],
) -> List[Tuple[str, Decimal]]:
    """Validate allocation slices against the vocabulary + the transaction.

    Used by both :func:`create_transaction` and the
    ``PUT /transactions/{id}/allocations`` surface (S4 wiring). Raises
    ``ValueError`` for an unknown/duplicate name, a slice exceeding the
    transaction amount, or slices on a non-income (or transfer) row.
    """
    # §12.7zxp: the policy's ``accepts_allocations`` IS the income-only
    # rule (transfer/refund/unknown categories all answer False).
    policy = policy_module.policy_lookup(db, transaction.category)
    if entries and not (policy is not None and policy.accepts_allocations):
        raise ValueError("Allocations are only valid on income transactions")
    amount = parse_decimal(transaction.amount, field="transactions.amount")
    vocabulary = {value.lower() for value in incomes_service.list_allocations(db)}
    seen: set = set()
    validated: List[Tuple[str, Decimal]] = []
    for allocation, entry_amount in entries:
        key = allocation.lower()
        if key not in vocabulary:
            raise ValueError(f"Unknown allocation: {allocation}")
        if key in seen:
            raise ValueError(f"Duplicate allocation: {allocation}")
        seen.add(key)
        if entry_amount > amount:
            raise ValueError(
                f"Allocation {allocation!r} exceeds the transaction amount"
            )
        validated.append((allocation, entry_amount))
    return validated


def validate_payload_allocations(
    db: Session,
    category: str,
    amount: Decimal,
    entries: List[Tuple[str, Decimal]],
) -> List[Tuple[str, Decimal]]:
    """Validate slices before the transaction row exists (create path).

    Mirrors :func:`validate_allocations` for a not-yet-persisted
    transaction (the create path validates before the row exists).
    """
    # §12.7zxp: the policy's ``accepts_allocations`` IS the income-only
    # rule (transfer/refund/unknown categories all answer False).
    policy = policy_module.policy_lookup(db, category)
    if entries and not (policy is not None and policy.accepts_allocations):
        raise ValueError("Allocations are only valid on income transactions")
    vocabulary = {value.lower() for value in incomes_service.list_allocations(db)}
    seen: set = set()
    validated: List[Tuple[str, Decimal]] = []
    for allocation, entry_amount in entries:
        key = allocation.lower()
        if key not in vocabulary:
            raise ValueError(f"Unknown allocation: {allocation}")
        if key in seen:
            raise ValueError(f"Duplicate allocation: {allocation}")
        seen.add(key)
        if entry_amount > amount:
            raise ValueError(
                f"Allocation {allocation!r} exceeds the transaction amount"
            )
        validated.append((allocation, entry_amount))
    return validated


def replace_transaction_allocations(
    db: Session,
    transaction: Transaction,
    entries: List[Tuple[str, Decimal]],
) -> None:
    """Validate + persist one transaction's allocation slices (S4 wiring)."""
    validated = validate_allocations(db, transaction, entries)
    incomes_service.replace_allocations(db, transaction, validated)
    db.commit()


def _child_support_impact(
    transactions: List[Transaction],
) -> Dict[str, Any]:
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
        "number_of_child_support_payments": len(flagged),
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
    # S2: transfer legs are inter-account moves (D2), never income or
    # expenses — they leave both buckets regardless of sign.
    transfers = _transfer_categories(db)
    income_by_category: Dict[str, Decimal] = defaultdict(lambda: ZERO)
    expenses_by_category: Dict[str, Decimal] = defaultdict(lambda: ZERO)
    total_income = ZERO
    total_expenses = ZERO

    for transaction in transactions:
        if transaction.category in transfers:
            continue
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
        "child_support": _child_support_impact(transactions),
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
    # §12.7zxp: the policy lookup — the ``None`` keeps the unknown
    # category 400; a transfer category belongs to neither schedule kind
    # (S2): its rows are inter-account moves, not recurring schedules.
    policy = policy_module.policy_lookup(db, category)
    if policy is None:
        raise ValueError(f"Unknown category: {category}")
    if policy.kind == "transfer":
        label = "income" if kind == "income" else "payment"
        raise ValueError(f"Category {category} is not a valid {label} category")
    if policy.accepts_allocations != (kind == "income"):
        label = "income" if kind == "income" else "payment"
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
        cadence=payload.cadence,
        notes=payload.notes.strip(),
        account_id=payload.account_id,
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
    if data.get("cadence") is not None:
        entry.cadence = str(data["cadence"])
    if data.get("notes") is not None:
        entry.notes = data["notes"].strip()
    if "account_id" in data:
        # Explicit ``account_id`` key: bind to the given account, or unbind
        # when the value is null (the Banking-settings backfill surface).
        entry.account_id = data["account_id"]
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


# ---------------------------------------------------------------------------
# Recurring-pattern detection (transaction history -> schedule suggestions)
# ---------------------------------------------------------------------------


def _month_key(value: datetime) -> int:
    """Calendar month ordinal (``year * 12 + month - 1``) for frequency math."""
    return value.year * 12 + value.month - 1


def _month_key_to_date(index: int) -> date:
    """First-of-month :class:`date` for a :func:`_month_key` ordinal."""
    year, month0 = divmod(index, 12)
    return date(year, month0 + 1, 1)


def _normalize_description(value: str) -> str:
    """Lowercase, strip and collapse internal whitespace of a description."""
    return " ".join(value.strip().lower().split())


def _most_common(values: List[str]) -> str:
    """Most frequent value; ties break alphabetically (deterministic)."""
    counts: Dict[str, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return max(counts.items(), key=lambda pair: (pair[1], pair[0]))[0]


def _median_money(values: List[Decimal]) -> Decimal:
    """Median of the values, quantized to cents with ROUND_HALF_UP."""
    ordered = sorted(values)
    count = len(ordered)
    middle = count // 2
    if count % 2:
        result = ordered[middle]
    else:
        result = (ordered[middle - 1] + ordered[middle]) / Decimal("2")
    return result.quantize(CENT, rounding=ROUND_HALF_UP)


def suggest_recurring_entries(
    db: Session,
    *,
    months: int = RECURRING_SUGGESTION_DEFAULT_MONTHS,
    min_occurrences: int = RECURRING_SUGGESTION_DEFAULT_MIN_OCCURRENCES,
    kind: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Detect repeating monthly transaction patterns and return suggested
    recurring-schedule payloads, most frequent first (capped at
    ``RECURRING_SUGGESTION_MAX_SUGGESTIONS``).

    Deterministic and Decimal-only. The anchor is the latest stored
    transaction date (so results stay stable and testable without freezing
    wall-clock time); the window is ``months`` calendar months back through
    the anchor. Child-support rows are excluded. Groups are keyed by
    (normalized description, category, amount sign); a group qualifies when
    it spans at least ``min_occurrences`` consecutive distinct calendar
    months with exactly one transaction per month (ambiguous groups with two
    or more rows in one month are dropped deterministically), and every
    amount sits within ``max(10% of the median, 1.00)`` of the median
    absolute amount (median quantized to cents, ROUND_HALF_UP).
    ``start_date`` is the most recent occurrence date. ``existing`` is true
    when a matching schedule already exists (same kind, same normalized
    description, equal amount); those are still returned so the UI can show
    an "Already scheduled" badge. Only ``monthly`` cadence is detected in v1.
    """
    latest = db.scalars(
        select(Transaction.date).order_by(Transaction.date.desc())
    ).first()
    if latest is None:
        return []
    window_start = datetime.combine(
        _month_key_to_date(_month_key(latest) - months), time.min
    )
    rows = list(
        db.scalars(
            select(Transaction)
            .where(Transaction.date >= window_start)
            .where(Transaction.date <= latest)
            .order_by(Transaction.date, Transaction.id)
        ).all()
    )

    groups: Dict[Tuple[str, str, bool], List[Transaction]] = {}
    for transaction in rows:
        if transaction.is_child_support:
            continue
        amount = parse_decimal(transaction.amount, field="amount")
        if amount == ZERO:
            continue
        normalized = _normalize_description(transaction.description)
        if not normalized:
            continue
        key = (normalized, transaction.category.strip(), amount > ZERO)
        groups.setdefault(key, []).append(transaction)

    suggestions: List[Dict[str, Any]] = []
    for (normalized, _category, is_income), transactions in groups.items():
        by_month: Dict[int, List[Transaction]] = {}
        for transaction in transactions:
            by_month.setdefault(_month_key(transaction.date), []).append(transaction)
        months_index = sorted(by_month)
        if len(months_index) < min_occurrences:
            continue
        if any(len(by_month[index]) != 1 for index in months_index):
            continue
        consecutive = all(
            months_index[index + 1] - months_index[index] == 1
            for index in range(len(months_index) - 1)
        )
        if not consecutive:
            continue
        amounts = [
            abs(parse_decimal(by_month[index][0].amount, field="amount"))
            for index in months_index
        ]
        median = _median_money(amounts)
        tolerance = max(median * Decimal("0.10"), Decimal("1.00"))
        if any(abs(value - median) > tolerance for value in amounts):
            continue
        suggested_kind = "income" if is_income else "payment"
        if kind is not None and suggested_kind != kind:
            continue
        occurrences = [by_month[index][0] for index in months_index]
        description = _most_common([row.description.strip() for row in occurrences])
        category = _most_common([row.category.strip() for row in occurrences])
        existing = any(
            entry.kind == suggested_kind
            and _normalize_description(entry.description) == normalized
            and parse_decimal(entry.amount, field="amount") == median
            for entry in db.scalars(select(RecurringEntry)).all()
        )
        latest_occurrence = max(occurrences, key=lambda row: row.date)
        suggestions.append(
            {
                "kind": suggested_kind,
                "description": description,
                "category": category,
                "amount": median,
                "start_date": latest_occurrence.date.date(),
                "cadence": "monthly",
                "occurrence_count": len(occurrences),
                "months_covered": len(months_index),
                "existing": existing,
            }
        )

    suggestions.sort(
        key=lambda item: (-int(item["occurrence_count"]), str(item["description"]))
    )
    return suggestions[:RECURRING_SUGGESTION_MAX_SUGGESTIONS]
