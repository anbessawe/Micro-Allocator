"""Banking section services — the S5 forecast wiring (§5.5/R6, D6/D13).

Two deterministic reports, no LLM:

- ``banking_balance_forecast`` — per-account balance curves. Each bound
  account gets a historical curve (cumulative net from its bound
  transactions, trailing ``months``) plus a projection: the trailing-12
  month average net extended forward ``projection_months``. Accounts with
  no bound transactions are omitted (the backfill surface owns them).
- ``debt_summary`` — the D13 combined mortgage/debt view: the latest
  committed statement per loan (keyed by ``(lender, loan_number)``, so
  two mortgages are two rows), each with its remaining balance, rate and
  payment, plus the combined totals. Per-loan payoff planning stays the
  §11.9 planner's job (``/api/payments/mortgage-planner``).

Money is Decimal TEXT everywhere.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import Account, MortgageStatement, Transaction

ZERO = Decimal("0.00")

#: Trailing window for the historical curves (months).
_BANKING_HISTORY_MONTHS = 12
#: Default projection horizon for the balance curves (months).
_BANKING_PROJECTION_MONTHS = 12
#: Cap on the projection horizon (keeps the chart readable).
_BANKING_PROJECTION_MAX_MONTHS = 60
#: Average-net window feeding the projection (months).
_BANKING_AVERAGE_WINDOW_MONTHS = 12


def _month_label(moment: datetime) -> str:
    return f"{moment.year:04d}-{moment.month:02d}"


def _advance_month(label: str, steps: int) -> str:
    """``label`` + ``steps`` months, as ``YYYY-MM`` (steps may be negative)."""
    year, month = (int(part) for part in label.split("-"))
    index = year * 12 + (month - 1) + steps
    point_year, point_month = divmod(index, 12)
    return f"{point_year:04d}-{point_month + 1:02d}"


# ---------------------------------------------------------------------------
# Balance curves (§5.5: per-account balance curves)
# ---------------------------------------------------------------------------


def banking_balance_forecast(
    db: Session,
    *,
    months: int = _BANKING_HISTORY_MONTHS,
    projection_months: int = _BANKING_PROJECTION_MONTHS,
) -> Dict[str, Any]:
    """Per-account historical balance curves + trailing-average projections.

    Historical: the cumulative net of the account's bound transactions over
    the trailing ``months`` months (anchored at the first month with a row;
    months before it carry no row). Projection: the trailing-12-month
    average net extended forward ``projection_months`` months, one point
    per month, starting from the last historical balance.
    """
    if months < 1 or months > 120:
        raise ValueError("Months must be between 1 and 120")
    if projection_months < 1 or projection_months > _BANKING_PROJECTION_MAX_MONTHS:
        raise ValueError(
            f"Projection months must be between 1 and {_BANKING_PROJECTION_MAX_MONTHS}"
        )

    accounts = list(db.scalars(select(Account).order_by(Account.id.asc())).all())
    nets: Dict[int, Dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    for transaction in db.scalars(select(Transaction)).all():
        if transaction.account_id is None:
            continue
        amount = money(
            parse_decimal(transaction.amount, field="transactions.amount"),
            field="transactions.amount",
        )
        nets[transaction.account_id][_month_label(transaction.date)] += amount

    now_label = _month_label(datetime.now(timezone.utc))
    curves: List[Dict[str, Any]] = []
    for account in accounts:
        monthly = nets.get(account.id)
        if not monthly:
            continue
        history_labels = sorted(monthly)[-months:]
        if not history_labels:
            continue
        balance = ZERO
        history_points: List[Dict[str, Any]] = []
        for label in history_labels:
            balance += monthly[label]
            history_points.append({"month": label, "balance": money(balance, field="balance")})

        # Trailing-average projection: the mean of the last
        # ``_BANKING_AVERAGE_WINDOW_MONTHS`` monthly nets, extended forward.
        window = [monthly[label] for label in history_labels][
            -_BANKING_AVERAGE_WINDOW_MONTHS:
        ]
        average = sum(window) / Decimal(len(window))
        average = money(average, field="average_net")
        projection_points: List[Dict[str, Any]] = []
        projected = balance
        label = history_labels[-1]
        for _ in range(projection_months):
            label = _advance_month(label, 1)
            projected += average
            projection_points.append(
                {"month": label, "balance": money(projected, field="balance")}
            )

        curves.append(
            {
                "account": account,
                "history": history_points,
                "projection": projection_points,
                "average_monthly_net": average,
                "latest_balance": history_points[-1]["balance"],
            }
        )

    return {
        "months": months,
        "projection_months": projection_months,
        "curves": curves,
    }


# ---------------------------------------------------------------------------
# Debt summary (D6/D13: per-loan cards + combined summary)
# ---------------------------------------------------------------------------


def _loan_key(statement: MortgageStatement) -> Tuple[str, str]:
    """The loan identity: ``(lender, loan_number)`` — two mortgages, two keys."""
    return (
        statement.lender.strip().lower(),
        statement.loan_number.strip(),
    )


def debt_summary(db: Session) -> Dict[str, Any]:
    """The latest committed statement per loan + combined totals (D13).

    Loans are keyed by ``(lender, loan_number)``; the newest statement per
    key wins (``created_at``, then id). A statement without a positive
    ``remaining_balance`` contributes no balance to the totals but still
    shows its row (the statement exists; the balance is just unknown).
    """
    statements = list(
        db.scalars(
            select(MortgageStatement).order_by(
                MortgageStatement.created_at.asc(), MortgageStatement.id.asc()
            )
        ).all()
    )
    latest: Dict[Tuple[str, str], MortgageStatement] = {}
    for statement in statements:
        latest[_loan_key(statement)] = statement

    loans: List[Dict[str, Any]] = []
    total_balance = ZERO
    total_payment = ZERO
    loan_count = 0
    for statement in sorted(latest.values(), key=lambda row: _loan_key(row)):
        balance: Optional[Decimal] = None
        if statement.remaining_balance is not None:
            parsed = parse_decimal(
                statement.remaining_balance, field="remaining_balance"
            )
            if parsed > ZERO:
                balance = money(parsed, field="remaining_balance")
                total_balance += balance
        payment: Optional[Decimal] = None
        if statement.total_payment is not None:
            parsed = parse_decimal(statement.total_payment, field="total_payment")
            if parsed > ZERO:
                payment = money(parsed, field="total_payment")
                total_payment += payment
        if balance is not None or payment is not None:
            loan_count += 1
        loans.append(
            {
                "statement": statement,
                "remaining_balance": balance,
                "monthly_payment": payment,
                "interest_rate_percent": statement.interest_rate_percent,
            }
        )

    return {
        "loans": loans,
        "total_balance": money(total_balance, field="total_balance"),
        "total_monthly_payment": money(total_payment, field="total_monthly_payment"),
        "loan_count": loan_count,
    }