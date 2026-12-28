"""S3 reconciliation service (§5.4/R4) — deterministic, no LLM.

Three reconciliations over the S1/S2 backbone:

- **Deposit reconciliation**: per calendar month, the expected inflow from
  the account-bound recurring income schedules (cadence-aware, duration
  bounded) versus the actual positive transactions bound to the account.
  The variance is what the user investigates; the W-2 gross-baseline card
  (D5) lands once the W-2 template exists.
- **Transfer reconciliation**: every transfer's leg-accounting status —
  both legs linked with directions AND both account sides bound — with
  surplus/unpaired legs flagged for the Banking-settings backfill.
- **Loan reconciliation**: per bound payment schedule, the months with a
  matching bound outflow (matched), months whose outflow total differs or
  is missing (mismatched) and bound outflow months with no schedule behind
  them (unscheduled).

All money is Decimal TEXT (``api.database.money``); all comparisons are
exact Decimal equality — no floats anywhere.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, UTC
from decimal import Decimal
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import Account, FinancialCategory, RecurringEntry, Transaction, Transfer
from api.schemas import (
    DepositReconciliationRow,
    LoanReconciliationRow,
    ReconciliationResponse,
    TransferRow,
    TransferReconciliationRow,
)
from api.services import derive
from api.services import sections as sections_service

ZERO = Decimal("0.00")

#: Reconcile the most recent N months (schedules and transactions alike).
#: Bounded so the report stays cheap and deterministic.
_RECONCILIATION_MONTHS = 24

#: How many trailing months the deposit alert inspects for a missing
#: expected deposit (the current month plus the two before it). Older gaps
#: stay visible in the reconciliation grid but stop nagging.
_MISSING_DEPOSIT_LOOKBACK_MONTHS = 3


def _month_label(moment: datetime) -> str:
    return f"{moment.year:04d}-{moment.month:02d}"


def _month_labels(count: int) -> List[str]:
    """``count`` ascending ``YYYY-MM`` labels ending with the current month.

    The reconciliation window is TRAILING: the most recent ``count`` months
    including this one. Future scheduled months are not reconciled — a
    schedule that starts next month has not paid yet, so counting its
    future months as mismatches would flag every fresh schedule.
    """
    now = datetime.now(UTC).date()
    year, month = now.year, now.month
    # Walk back ``count - 1`` months, then append the current month.
    for _ in range(count - 1):
        month -= 1
        if month < 1:
            month = 12
            year -= 1
    labels: List[str] = []
    cursor_year, cursor_month = year, month
    for _ in range(count):
        labels.append(f"{cursor_year:04d}-{cursor_month:02d}")
        cursor_month += 1
        if cursor_month > 12:
            cursor_month = 1
            cursor_year += 1
    return labels


def _collapse(value: str) -> str:
    return " ".join(str(value).split())


def _account_label(account: Optional[Account]) -> str:
    """Display label for an account ("" when the account is missing)."""
    if account is None:
        return ""
    label = _collapse(account.label)
    if label != "":
        return label
    institution = _collapse(account.institution)
    number = _collapse(account.account_number)
    if number != "":
        return f"{institution} {number}" if institution else number
    return institution


def _schedule_occurrences(entry: RecurringEntry, labels: List[str]) -> List[str]:
    """The ``YYYY-MM`` labels this schedule pays into (cadence-aware).

    Reuses :func:`api.services.sections._occurrence_offsets` so cadence,
    one-time schedules and duration bounds behave exactly like the forecast
    engine.
    """
    occurrences = sections_service._occurrence_offsets(entry, labels)
    return [labels[index] for index, _offset in occurrences]


def _schedule_expected(
    entries: List[RecurringEntry], labels: List[str]
) -> Dict[str, Decimal]:
    """Per-label expected total for a list of schedules (duration-bounded)."""
    totals = {label: ZERO for label in labels}
    for entry in entries:
        duration = int(entry.duration_months or 0)
        amount = money(parse_decimal(entry.amount, field="amount"), field="amount")
        for label_index, months_from_start in sections_service._occurrence_offsets(
            entry, labels
        ):
            if duration > 0 and months_from_start >= duration:
                continue
            totals[labels[label_index]] += amount
    return totals


def _bound_transactions(db: Session) -> List[Transaction]:
    return list(
        db.scalars(
            select(Transaction)
            .where(Transaction.account_id.is_not(None))
            .order_by(Transaction.date.asc(), Transaction.id.asc())
        ).all()
    )


def _income_schedule_map(db: Session) -> Dict[int, List[RecurringEntry]]:
    """Account-bound recurring INCOME schedules grouped by account id."""
    schedule_by_account: Dict[int, List[RecurringEntry]] = defaultdict(list)
    for entry in db.scalars(
        select(RecurringEntry).where(
            RecurringEntry.kind == "income",
            RecurringEntry.account_id.is_not(None),
        )
    ).all():
        schedule_by_account[int(entry.account_id)].append(entry)
    return schedule_by_account


def _actual_deposit_map(
    transactions: List[Transaction],
) -> Dict[int, Dict[str, Decimal]]:
    """Per-account per-month sum of the positive (deposit) transactions."""
    actual_by_account: Dict[int, Dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    for transaction in transactions:
        if transaction.account_id is None:
            continue
        amount = money(
            parse_decimal(transaction.amount, field="amount"), field="amount"
        )
        if amount > ZERO:
            key = _month_label(transaction.date)
            actual_by_account[transaction.account_id][key] += amount
    return actual_by_account


def _deposit_rows(
    db: Session,
    accounts: List[Account],
    labels: List[str],
    transactions: List[Transaction],
) -> List[DepositReconciliationRow]:
    """Per-account per-month expected-vs-actual deposit rows (§5.4).

    Only account-bound income schedules produce expected amounts; the
    actual side sums the account's positive transactions in the month.
    Months with neither expected nor actual inflow are omitted — the card
    shows gaps, not a full calendar.
    """
    schedule_by_account = _income_schedule_map(db)
    actual_by_account = _actual_deposit_map(transactions)

    account_labels = {account.id: _account_label(account) for account in accounts}
    rows: List[DepositReconciliationRow] = []
    for account_id, entries in schedule_by_account.items():
        expected = _schedule_expected(entries, labels)
        actual = actual_by_account.get(account_id, {})
        for label in labels:
            expected_amount = expected[label]
            actual_amount = actual.get(label, ZERO)
            if expected_amount == ZERO and actual_amount == ZERO:
                continue
            rows.append(
                DepositReconciliationRow(
                    month=label,
                    account_id=account_id,
                    account_label=account_labels.get(account_id, ""),
                    expected=money(expected_amount, field="expected"),
                    actual=money(actual_amount, field="actual"),
                    variance=money(actual_amount - expected_amount, field="variance"),
                )
            )
    # Deterministic order: month ascending, then account label/id.
    rows.sort(key=lambda row: (row.month, row.account_label, row.account_id or 0))
    return rows


def missing_deposit_months(
    db: Session,
    accounts: List[Account],
    transactions: List[Transaction],
    *,
    labels: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """Account-bound income schedules whose expected month saw NO deposit.

    The two-track income model: an accepted recurring schedule is the
    EXPECTED income, the account's actual deposits are the REALIZED
    income. This flags the months (within the most recent
    ``_MISSING_DEPOSIT_LOOKBACK_MONTHS`` trailing months) where a schedule
    expected a deposit but the account realized nothing at all — a partial
    deposit is a variance (the reconciliation grid), not a miss. Months
    before the schedule started and months past its duration bound never
    count. Deterministic; money travels as Decimal strings.

    Each entry: ``schedule_id``, ``description``, ``account_id``,
    ``account_label``, ``month`` (``YYYY-MM``), ``expected`` (the schedule's
    monthly amount), ``due_date`` (the schedule's start date, ISO — the
    earliest date the deposit could have landed).
    """
    if labels is None:
        labels = _month_labels(_MISSING_DEPOSIT_LOOKBACK_MONTHS)
    lookback = set(labels[-_MISSING_DEPOSIT_LOOKBACK_MONTHS:])
    account_labels = {account.id: _account_label(account) for account in accounts}
    actual_by_account = _actual_deposit_map(transactions)
    entries_out: List[Dict[str, Any]] = []
    for account_id, schedules in _income_schedule_map(db).items():
        actual = actual_by_account.get(account_id, {})
        for entry in schedules:
            start = entry.start_date
            start_date = start.date() if isinstance(start, datetime) else start
            if not isinstance(start_date, date):
                continue
            duration = int(entry.duration_months or 0)
            amount = money(
                parse_decimal(entry.amount, field="amount"), field="amount"
            )
            for label_index, months_from_start in sections_service._occurrence_offsets(
                entry, labels
            ):
                label = labels[label_index]
                if label not in lookback:
                    continue
                if duration > 0 and months_from_start >= duration:
                    continue
                if actual.get(label, ZERO) > ZERO:
                    continue
                entries_out.append(
                    {
                        "schedule_id": entry.id,
                        "description": _collapse(entry.description),
                        "account_id": account_id,
                        "account_label": account_labels.get(account_id, ""),
                        "month": label,
                        "expected": money(amount, field="expected"),
                        "due_date": start_date.isoformat(),
                    }
                )
    # Deterministic order: month ascending, then account label/id, then
    # schedule id.
    entries_out.sort(
        key=lambda item: (
            item["month"],
            item["account_label"],
            item["account_id"] or 0,
            item["schedule_id"] or 0,
        )
    )
    return entries_out


def _transfer_rows(db: Session, accounts: Dict[int, Account]) -> List[TransferReconciliationRow]:
    """Leg-accounting status for every transfer (§5.4 transfer reconciliation)."""
    legs_by_pair: Dict[int, List[Transaction]] = defaultdict(list)
    for transaction in db.scalars(
        select(Transaction).where(Transaction.transfer_pair_id.is_not(None))
    ).all():
        assert transaction.transfer_pair_id is not None
        legs_by_pair[transaction.transfer_pair_id].append(transaction)

    transfers = list(
        db.scalars(
            select(Transfer).order_by(
                Transfer.transfer_date.desc(), Transfer.id.desc()
            )
        ).all()
    )
    rows: List[TransferReconciliationRow] = []
    for transfer in transfers:
        legs = legs_by_pair.get(transfer.id, [])
        flag = ""
        if len(legs) != 2:
            flag = (
                "Legs unpaired" if len(legs) == 0 else f"Only {len(legs)} of 2 legs linked"
            )
        elif transfer.from_account_id is None or transfer.to_account_id is None:
            flag = "An account side is unbound"
        paired = len(legs) == 2 and flag == ""
        rows.append(
            TransferReconciliationRow(
                transfer=_transfer_row(transfer, accounts),
                paired=paired,
                flag=flag,
            )
        )
    return rows


def _transfer_row(transfer: Transfer, accounts: Dict[int, Account]) -> TransferRow:
    """The ledger row for one reconciliation transfer (S2 labels + bound flag)."""
    from_account = accounts.get(transfer.from_account_id) if transfer.from_account_id else None
    to_account = accounts.get(transfer.to_account_id) if transfer.to_account_id else None
    return TransferRow(
        id=transfer.id,
        transfer_date=transfer.transfer_date,
        amount=money(parse_decimal(transfer.amount, field="amount"), field="amount"),
        from_account_id=transfer.from_account_id,
        to_account_id=transfer.to_account_id,
        from_label=_account_label(from_account),
        to_label=_account_label(to_account),
        note=transfer.note,
        partially_bound=transfer.from_account_id is None
        or transfer.to_account_id is None,
    )


def _loan_rows(
    labels: List[str],
    transactions: List[Transaction],
    accounts: Dict[int, Account],
) -> List[LoanReconciliationRow]:
    """Bound payment schedules vs the account's bound outflows (§5.4)."""
    outflows_by_account: Dict[int, Dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    for transaction in transactions:
        if transaction.account_id is None:
            continue
        amount = money(
            parse_decimal(transaction.amount, field="amount"), field="amount"
        )
        if amount < ZERO:
            key = _month_label(transaction.date)
            outflows_by_account[transaction.account_id][key] += -amount

    rows: List[LoanReconciliationRow] = []
    for entry in _bound_payment_schedules():
        account = accounts.get(int(entry.account_id)) if entry.account_id else None
        schedule_months = set(_schedule_occurrences(entry, labels))
        expected_monthly = money(
            parse_decimal(entry.amount, field="amount"), field="amount"
        )
        outflows = outflows_by_account.get(int(entry.account_id), {})
        matched = 0
        mismatched = 0
        for label in labels:
            if label not in schedule_months:
                continue
            actual = outflows.get(label, ZERO)
            if actual == expected_monthly:
                matched += 1
            else:
                mismatched += 1
        unscheduled = sum(
            1
            for label, total in outflows.items()
            if label not in schedule_months and total > ZERO
        )
        rows.append(
            LoanReconciliationRow(
                description=_collapse(entry.description),
                category=entry.category,
                account_label=_account_label(account),
                account_id=entry.account_id,
                expected_monthly=expected_monthly,
                matched=matched,
                mismatched=mismatched,
                unscheduled=unscheduled,
                status="ok" if mismatched == 0 else "review",
            )
        )
    rows.sort(key=lambda row: (row.account_label, row.description))
    return rows


_BOUND_SCHEDULES: List[RecurringEntry] = []


def _bound_payment_schedules() -> List[RecurringEntry]:
    """The payment schedules loaded by :func:`reconciliation_report`.

    Module-level cache populated per report call so ``_loan_rows`` stays a
    pure function of (labels, transactions, accounts) — the report is the
    single entry point and reloads the cache each call.
    """
    return _BOUND_SCHEDULES


def _transfer_category_names(db: Session) -> frozenset:
    """The names of every ``is_transfer`` category (the auto-match guard)."""
    rows = db.scalars(
        select(FinancialCategory).where(FinancialCategory.is_transfer.is_(True))
    ).all()
    return frozenset(str(row.name) for row in rows)


def auto_reconcile_transfers(db: Session) -> int:
    """Pair leftover equal-amount transfer legs across accounts (§12.7zxh).

    The reconciliation section's auto match. Import pairing leaves a leg
    unpaired when its true counterpart lives on ANOTHER statement (the
    checking card payment whose inflow lands days later on the card's own
    statement) — this pairs those leftovers deterministically:

    - candidates: account-bound transfer-category transactions with no
      ``transfer_pair_id`` (the neutral ``transfer`` stamp or a displaced
      leg), ordered ``(date, id)``. §12.7zxy: a leg whose ``direction``
      is STAMPED participates even when its category was moved off the
      transfer names (the stamp is the pairing stage's own signal); an
      unstamped non-transfer row never pairs.
    - each negative (outflow) leg takes the first unconsumed positive
      (inflow) leg on a DIFFERENT account; the Transfer's from/to sides,
      date, note and amount follow the outflow leg (``pair_legs``'
      convention).
    - same-account legs and non-transfer rows never pair (a mortgage
      payment's counterpart is a category change, not a transfer).

    Returns the number of Transfer rows created. Commits the session.
    """
    transfer_names = _transfer_category_names(db)
    legs = list(
        db.scalars(
            select(Transaction)
            .where(
                Transaction.transfer_pair_id.is_(None),
                Transaction.account_id.is_not(None),
            )
            .order_by(Transaction.date.asc(), Transaction.id.asc())
        ).all()
    )
    by_amount: Dict[Decimal, List[Transaction]] = defaultdict(list)
    for transaction in legs:
        # §12.7zxy: the structural guard — a leg whose ``direction`` is
        # STAMPED (``transfer``/``inflow``/``outflow``) participates even
        # when its category was moved off the transfer names (the stamp
        # is the pairing stage's own signal); an unstamped non-transfer
        # row is a plain row and never pairs.
        if transaction.category not in transfer_names and transaction.direction is None:
            continue
        amount = money(
            parse_decimal(transaction.amount, field="transactions.amount"),
            field="transactions.amount",
        )
        if amount == ZERO:
            continue
        by_amount[abs(amount)].append(transaction)
    paired = 0
    for amount_key in sorted(by_amount):
        group = by_amount[amount_key]
        negatives = [
            transaction
            for transaction in group
            if parse_decimal(transaction.amount, field="transactions.amount") < ZERO
        ]
        positives = [
            transaction
            for transaction in group
            if parse_decimal(transaction.amount, field="transactions.amount") > ZERO
        ]
        consumed: set = set()
        for out_leg in negatives:
            out_amount = parse_decimal(
                out_leg.amount, field="transactions.amount"
            )
            for in_leg in positives:
                if in_leg.id in consumed:
                    continue
                if in_leg.account_id == out_leg.account_id:
                    continue
                transfer = Transfer(
                    from_account_id=out_leg.account_id,
                    to_account_id=in_leg.account_id,
                    amount=abs(money(out_amount, field="transactions.amount")),
                    transfer_date=out_leg.date,
                    note=out_leg.description,
                )
                db.add(transfer)
                db.flush()
                out_leg.transfer_pair_id = transfer.id
                out_leg.direction = derive.LEG_OUTFLOW
                in_leg.transfer_pair_id = transfer.id
                in_leg.direction = derive.LEG_INFLOW
                consumed.add(in_leg.id)
                paired += 1
                break
    db.commit()
    return paired


def reconciliation_report(db: Session) -> ReconciliationResponse:
    """The full Banking reconciliation summary (§5.4/R4).

    Deterministic: one pass over the bound transactions + the bound
    schedules; no LLM, no floats. ``status`` is ``"review"`` when any
    transfer is flagged or any loan row is in review.
    """
    accounts_rows = list(db.scalars(select(Account)).all())
    accounts = {account.id: account for account in accounts_rows}
    labels = _month_labels(_RECONCILIATION_MONTHS)
    transactions = _bound_transactions(db)

    global _BOUND_SCHEDULES
    _BOUND_SCHEDULES = list(
        db.scalars(
            select(RecurringEntry)
            .where(
                RecurringEntry.kind == "payment",
                RecurringEntry.account_id.is_not(None),
            )
            .order_by(RecurringEntry.start_date.asc(), RecurringEntry.id.asc())
        ).all()
    )

    deposits = _deposit_rows(db, accounts_rows, labels, transactions)
    missing_deposits = missing_deposit_months(db, accounts_rows, transactions)
    transfers = _transfer_rows(db, accounts)
    loans = _loan_rows(labels, transactions, accounts)

    flagged = sum(1 for row in transfers if not row.paired)
    loan_review = any(row.status == "review" for row in loans)
    return ReconciliationResponse(
        deposits=deposits,
        missing_deposit_count=len(missing_deposits),
        transfers=transfers,
        loans=loans,
        flagged_transfer_count=flagged,
        status="review" if flagged > 0 or loan_review else "ok",
    )
