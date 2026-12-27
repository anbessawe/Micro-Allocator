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
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
import re
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import (
    Account,
    MortgageStatement,
    MortgageStatementActivity,
    MortgageStatementPayment,
    Transaction,
)

ZERO = Decimal("0.00")

#: Trailing window for the historical curves (months).
_BANKING_HISTORY_MONTHS = 12
#: Default projection horizon for the balance curves (months).
_BANKING_PROJECTION_MONTHS = 12
#: Cap on the projection horizon (keeps the chart readable).
_BANKING_PROJECTION_MAX_MONTHS = 60
#: Average-net window feeding the projection (months).
_BANKING_AVERAGE_WINDOW_MONTHS = 12
#: Planner horizon for the paid-to-date payoff-month estimate (months).
#: Same default as the §11.9 mortgage planner.
_DEBT_PLANNER_MONTHS = 360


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


#: §12.7zp: a lender's parenthetical suffix (``Navy Federal Credit Union
#: (NFCU)``) is noise the statement extractors emit inconsistently — the
#: SAME loan lands under two keys and the debt summary shows the loan
#: twice (one with the newer statements, one stale). The key strips the
#: trailing parenthetical so both names collapse to one loan; the
#: display lender (the newest statement's own text) still shows verbatim.
_LENDER_SUFFIX_RE = re.compile(r"\s*\([^()]*\)\s*$")


def _loan_key(statement: MortgageStatement) -> Tuple[str, str]:
    """The loan identity: ``(lender, loan_number)`` — two mortgages, two keys.

    §12.7zp: the lender is normalized — whitespace-collapsed, lowercased,
    and any trailing parenthetical stripped — so ``Navy Federal Credit
    Union`` and ``Navy Federal Credit Union (NFCU)`` key to ONE loan.
    """
    return (
        _LENDER_SUFFIX_RE.sub(
            "", statement.lender.strip(),
        ).strip().lower(),
        statement.loan_number.strip(),
    )


def _debt_plan(
    process_doc_service: Any, statement: MortgageStatement
) -> Optional[Dict[str, Any]]:
    """The planner's amortization for the LATEST statement, or None.

    Fail-safe: any planner rejection (no positive balance/payment, missing
    rate, negative rate) yields ``None`` — the paid-to-date view never
    breaks because the planner cannot run.
    """
    try:
        plan = process_doc_service.mortgage_payoff_plan(statement, months=_DEBT_PLANNER_MONTHS)
    except ValueError:
        return None
    return plan


def _statement_payments(db: Session, statement_id: int) -> List[MortgageStatementPayment]:
    """§12.7zxl: one statement's past-payment children, statement order.

    The same query the mortgage-statements LIST endpoint runs (the models
    carry no ORM relationship by convention) — the debt summary's statement
    payloads used to ship ``payments: []`` (the ORM row's schema default),
    so the DebtSummaryCard had no history to render.
    """
    return list(
        db.scalars(
            select(MortgageStatementPayment)
            .where(MortgageStatementPayment.statement_id == statement_id)
            .order_by(
                MortgageStatementPayment.payment_date.asc(),
                MortgageStatementPayment.id.asc(),
            )
        ).all()
    )


def _statement_activity(db: Session, statement_id: int) -> List[MortgageStatementActivity]:
    """§12.7zxn: one statement's Transaction Activity lines, date order.

    The same per-statement child-query contract as
    :func:`_statement_payments` (the models carry no ORM relationship by
    convention) — the debt summary's loan dict carries them so the
    DebtSummaryCard's expanded detail can render the activity ledger.
    """
    return list(
        db.scalars(
            select(MortgageStatementActivity)
            .where(MortgageStatementActivity.statement_id == statement_id)
            .order_by(
                MortgageStatementActivity.activity_date.asc(),
                MortgageStatementActivity.id.asc(),
            )
        ).all()
    )


def debt_summary(db: Session) -> Dict[str, Any]:
    """The latest committed statement per loan + combined totals (D13).

    Loans are keyed by ``(lender, loan_number)``; the newest statement per
    key wins (``created_at``, then id). A statement without a positive
    ``remaining_balance`` contributes no balance to the totals but still
    shows its row (the statement exists; the balance is just unknown).

    Slice C adds the paid-to-date view per loan:

    - ``original_balance`` — reconstructed from the loan's FULL statement
      history: the newest statement's balance plus the principal every
      older statement applied (``total_payment − interest − escrow``).
      ``None`` when there is no history to reconstruct from (a single
      statement, or one whose balance is unknown).
    - ``paid_to_date_principal`` / ``paid_to_date_interest`` — the principal
      and interest paid so far. §12.7zqr: the principal's fallback (no
      older balance to anchor on) reads the loan's REAL payment-history
      children (``total − escrow`` per row — the statement's own
      per-payment figures) instead of decomposing the older statements'
      payment figures; the interest legs stay the older statements'
      recorded monthly interest (the history's interest is a running
      YTD total, never summed per row).
    - ``interest_remaining`` — the planner's total interest to payoff from
      the newest statement (None when the planner cannot run).
    - ``total_cost_to_date`` — principal + interest paid so far.
    - ``statements_on_record`` — every committed statement for the loan.
    - ``payoff_month`` — the planner's payoff month for the newest
      statement (fail-safe None).
    - ``percent_paid`` — principal paid over the reconstructed original,
      quantized to one decimal place (None without an original balance).
    """
    from api.services import process_doc as process_doc_service

    statements = list(
        db.scalars(
            select(MortgageStatement).order_by(
                MortgageStatement.created_at.asc(), MortgageStatement.id.asc()
            )
        ).all()
    )
    history: Dict[Tuple[str, str], List[MortgageStatement]] = defaultdict(list)
    for statement in statements:
        history[_loan_key(statement)].append(statement)
    latest: Dict[Tuple[str, str], MortgageStatement] = {
        key: rows[-1] for key, rows in history.items()
    }

    loans: List[Dict[str, Any]] = []
    total_balance = ZERO
    total_payment = ZERO
    total_paid_principal = ZERO
    total_paid_interest = ZERO
    total_original_balance = ZERO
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

        # Slice C: paid-to-date reconstruction over the loan's full history.
        loan_history = history[_loan_key(statement)]
        older = loan_history[:-1]
        # Older statements' known positive balances, chronologically.
        older_balances: List[Decimal] = []
        for row in older:
            if row.remaining_balance is None:
                continue
            parsed = parse_decimal(
                row.remaining_balance, field="remaining_balance"
            )
            if parsed > ZERO:
                older_balances.append(money(parsed, field="remaining_balance"))
        # PRIMARY signal — the observed paydown: the oldest known older
        # balance minus the latest balance. Exact ground truth from the
        # statements themselves (no payment decomposition needed).
        paid_principal = ZERO
        if older_balances and balance is not None:
            paid_principal = money(older_balances[0] - balance, field="paid_principal")
            if paid_principal < ZERO:
                # The balance grew (extra borrowing): no net paydown.
                paid_principal = ZERO
        else:
            # §12.7zqr: FALLBACK — no older balance to anchor on: read the
            # loan's REAL payment-history children instead of decomposing
            # the older statements' payment figures (the approximation the
            # user flagged). The history's principal leg IS
            # ``total − escrow`` — the statement's own per-payment figures
            # (the map's "Paid Last Month" column: ``principal`` carries
            # the row's Principal leg when the statement prints it, else
            # total − escrow). EVERY statement of the loan's history
            # contributes its children (the newest statement itself is a
            # snapshot, but its HISTORY rows are past payments too).
            for row in loan_history:
                for child in _statement_payments(db, row.id):
                    total = child.total
                    if total is None:
                        continue
                    escrow = child.escrow if child.escrow is not None else ZERO
                    principal = parse_decimal(total, field="total") - money(
                        escrow, field="escrow"
                    )
                    if principal > ZERO:
                        paid_principal += principal
            paid_principal = money(paid_principal, field="paid_principal")
        # §12.7zqr: interest — the older statements' recorded monthly
        # interest legs (a per-payment ledger has no interest leg of its
        # own; the history's interest leg rides the row's ``interest``
        # column — §12.7zvw renamed it from ``ytd_interest``, which always
        # held the last-month Interest figure).
        paid_interest = ZERO
        for row in older:
            if row.interest is not None:
                paid_interest += money(
                    parse_decimal(row.interest, field="interest"),
                    field="interest",
                )
        paid_interest = money(paid_interest, field="interest")
        # The reconstructed original anchors ONLY on an observed older
        # balance (the fallback decomposition has no anchor → null).
        original_balance: Optional[Decimal] = None
        if balance is not None and older_balances:
            original_balance = money(
                balance + paid_principal, field="original_balance"
            )
            if original_balance > ZERO:
                total_original_balance += original_balance
        total_paid_principal += paid_principal
        total_paid_interest += paid_interest

        percent_paid: Optional[Decimal] = None
        if original_balance is not None and original_balance > ZERO:
            percent_paid = (
                paid_principal / original_balance * Decimal("100")
            ).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)

        interest_remaining: Optional[Decimal] = None
        payoff_month: Optional[str] = None
        if balance is not None and payment is not None:
            plan = _debt_plan(process_doc_service, statement)
            if plan is not None:
                payoff = plan.get("payoff_month")
                if payoff is not None:
                    payoff_month = str(payoff)
                try:
                    interest_remaining = money(
                        plan["total_interest"], field="total_interest"
                    )
                except (KeyError, TypeError, ValueError):
                    interest_remaining = None

        loans.append(
            {
                "statement": statement,
                # §12.7zxl: the statement's past-payment children ride the
                # payload (the list endpoint's contract) — the loan dict's
                # own ``payments`` key (NOT the statement's, which the ORM
                # row validates with its ``[]`` default); without it the
                # DebtSummaryCard had no history to render.
                "payments": _statement_payments(db, statement.id),
                # §12.7zxn/zxo: the statement's Transaction Activity
                # lines ride the loan dict too — the DebtSummaryCard's
                # expanded detail renders them (same child-query contract
                # as ``payments``; the statement ORM row ships none).
                "activity": _statement_activity(db, statement.id),
                "remaining_balance": balance,
                "monthly_payment": payment,
                "interest_rate_percent": statement.interest_rate_percent,
                "original_balance": original_balance,
                "paid_to_date_principal": paid_principal,
                "paid_to_date_interest": paid_interest,
                "interest_remaining": interest_remaining,
                "total_cost_to_date": money(
                    paid_principal + paid_interest, field="total_cost_to_date"
                ),
                "statements_on_record": len(loan_history),
                "payoff_month": payoff_month,
                "percent_paid": percent_paid,
            }
        )

    return {
        "loans": loans,
        "total_balance": money(total_balance, field="total_balance"),
        "total_monthly_payment": money(total_payment, field="total_monthly_payment"),
        "loan_count": loan_count,
        "total_original_balance": money(
            total_original_balance, field="total_original_balance"
        ),
        "total_paid_to_date_principal": money(
            total_paid_principal, field="total_paid_to_date_principal"
        ),
        "total_paid_to_date_interest": money(
            total_paid_interest, field="total_paid_to_date_interest"
        ),
    }
