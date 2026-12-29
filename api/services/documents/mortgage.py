"""The mortgage family: prompt, warnings, coerce, commit, schedule suggestions, payoff plan.

§12.7zzz12: MOVED from ``api/services/process_doc.py`` — the whole
mortgage kind: its prompt + ``mortgage_warnings`` + ``_coerce_mortgage``
(they live here, not in ``reconcile.py``, because the commit and
the schedule planner are the family's consumers), the
fingerprint-upsert commit, the schedule-suggestion/planner pair
and the statement delete.
"""

from __future__ import annotations


from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import (
    MortgageStatement,
    MortgageStatementActivity,
    MortgageStatementPayment,
)
from api.services.documents.bank import _parse_date
from api.services.documents.reconcile import _money_text
from api.services.documents.schemas import (
    _MORTGAGE_MONEY_FIELDS,
    _PAYMENT_HISTORY_MONEY_FIELDS,
    ActivityRow,
    LoanFields,
    PaymentHistoryRow,
)
from api.statement_map import MORTGAGE_MAP, render_sections

#: §12.7zzz12: the quantize scale the ``_coerce_mortgage`` legs ride
#: (moved with the family — ``parsing._RATE_SCALE`` stays the OCR one).
_RATE_SCALE = Decimal("0.0001")

def mortgage_prompt() -> str:
    """Extraction prompt for a mortgage statement (§12.7zw: the field
    semantics ride the schema's ``Field(description=...)``). §12.7zxd:
    the consumer-loan-bill statements' amount wording rides here — the
    statement prints "Regular Monthly Payment" / "TOTAL" / "Current Year
    Interest Paid" lines the bare schema words left the model guessing.
    §slice A: the section map (:data:`api.statement_map.MORTGAGE_MAP`)
    rides too — the due-payment fields come from the Payment Summary
    section ONLY and the past payments land in ``payment_history``.
    §12.7zpq (slice B): the model + prompt name the whole LOAN family —
    the same shape serves mortgage / auto / student / card-loan bills
    (statement 45's NFCU car-loan bill is the motivating document); the
    ``loan_type`` line captures WHICH kind the statement is."""
    return (
        "Extract the loan statement summary (mortgage, auto, student or "
        "card loan) from the document as JSON matching the schema. Send "
        "every money value as a decimal string without currency symbols; "
        "use null when a field is absent. statement_date is ISO "
        "(YYYY-MM-DD); interest_rate_percent is a percent (e.g. 6.5 for "
        "6.5%); due_day is 1-31. loan_type names the loan family the "
        "statement is (\"mortgage\", \"auto\", \"student\" or \"card\"). "
        "When the statement shows a 'Regular Monthly Payment', 'Payment "
        "Due' or 'TOTAL' amount, that is the total_payment. When it shows "
        "'Current Year Interest Paid' or an interest breakdown, that is "
        "the interest. payment_history holds one row per past payment "
        "(the Payment History / Transaction Ledger section); each row's "
        "money values are decimal strings, its payment_date is ISO.\n"
        + render_sections(MORTGAGE_MAP)
    )

def mortgage_warnings(fields: LoanFields) -> List[str]:
    """Reconciliation warnings for one extracted mortgage statement."""
    warnings: List[str] = []
    if (
        fields.total_payment is not None
        and fields.principal is not None
        and fields.interest is not None
        and fields.escrow is not None
    ):
        parts = fields.principal + fields.interest + fields.escrow
        if abs(parts - fields.total_payment) > Decimal("0.01"):
            warnings.append(
                f"Principal + interest + escrow ({_money_text(parts)}) does not "
                f"equal the total payment ({_money_text(fields.total_payment)})."
            )
    if fields.due_day is not None and not 1 <= fields.due_day <= 31:
        warnings.append(f"Due day {fields.due_day} is outside 1-31.")
    if fields.remaining_balance is not None and fields.remaining_balance < Decimal("0"):
        warnings.append("Remaining balance is negative; verify the statement.")
    if (
        fields.interest_rate_percent is not None
        and not (Decimal("0") < fields.interest_rate_percent <= Decimal("20"))
    ):
        warnings.append(
            f"Interest rate {fields.interest_rate_percent}% is outside the "
            "plausible 0-20% range."
        )
    return warnings

def _coerce_mortgage(fields: LoanFields) -> LoanFields:
    updates: Dict[str, Any] = {}
    for name in _MORTGAGE_MONEY_FIELDS:
        value = getattr(fields, name)
        if value is not None:
            updates[name] = money(value, field=name)
    # §12.7zpq (slice B): the loan family normalizes the same way — a
    # case/whitespace variant of a known kind reads as that kind, an
    # unknown word degrades to the "mortgage" default (the field never
    # fails the extraction).
    loan_type = " ".join(str(fields.loan_type).lower().split())
    if loan_type not in ("mortgage", "auto", "student", "card"):
        loan_type = "mortgage"
    updates["loan_type"] = loan_type
    if fields.interest_rate_percent is not None:
        updates["interest_rate_percent"] = parse_decimal(
            fields.interest_rate_percent, field="interest_rate_percent"
        ).quantize(_RATE_SCALE, rounding=ROUND_HALF_UP)
    updates["lender"] = fields.lender.strip()
    updates["loan_number"] = fields.loan_number.strip()
    if fields.statement_date is not None:
        try:
            updates["statement_date"] = date.fromisoformat(
                fields.statement_date.strip()
            ).isoformat()
        except ValueError:
            updates["statement_date"] = None
    # §12.7zxn: the maturity date rides the same ISO repair — an
    # unparseable value degrades to null (the field clears, the rest of
    # the extraction survives), mirroring the statement-date path.
    if fields.maturity_date is not None:
        try:
            updates["maturity_date"] = date.fromisoformat(
                fields.maturity_date.strip()
            ).isoformat()
        except ValueError:
            updates["maturity_date"] = None
    # §slice A: the payment-history rows are untrusted input like every
    # other field — each row's money quantizes to cents and its date
    # normalizes to ISO. An unparseable date degrades to null (the row
    # survives; the date cell does not), mirroring the statement-date
    # repair above.
    history: List[PaymentHistoryRow] = []
    for row in fields.payment_history:
        row_updates: Dict[str, Any] = {}
        for name in _PAYMENT_HISTORY_MONEY_FIELDS:
            value = getattr(row, name)
            if value is not None:
                row_updates[name] = money(value, field=name)
        if row.payment_date is not None:
            try:
                row_updates["payment_date"] = date.fromisoformat(
                    row.payment_date.strip()
                ).isoformat()
            except ValueError:
                row_updates["payment_date"] = None
        history.append(row.model_copy(update=row_updates))
    updates["payment_history"] = history
    # §12.7zxn: the Transaction Activity rows are untrusted input too —
    # each line's charges/payments quantize to cents and its date
    # normalizes to ISO (an unparseable date degrades to null; the line
    # survives), same contract as the history rows above.
    activity: List[ActivityRow] = []
    for line in fields.activity_rows:
        line_updates: Dict[str, Any] = {"description": line.description.strip()}
        for name in ("charges", "payments"):
            value = getattr(line, name)
            if value is not None:
                line_updates[name] = money(value, field=name)
        if line.date is not None:
            try:
                line_updates["date"] = date.fromisoformat(
                    line.date.strip()
                ).isoformat()
            except ValueError:
                line_updates["date"] = None
        activity.append(line.model_copy(update=line_updates))
    updates["activity_rows"] = activity
    return fields.model_copy(update=updates)

def _commit_mortgage(
    db: Session, fields: LoanFields, fingerprint: str
) -> int:
    """Upsert one MortgageStatement row keyed by its source fingerprint.

    §slice A: the statements table used to be insert-only — committing the
    same file twice doubled the row (while the W-2/1099 commits upserted by
    key). Now: a statement whose ``source_sha256`` matches the fingerprint
    is UPDATED in place (the same non-None-overwrites setattr pattern
    ``_upsert_w2_tax_document`` uses; ``lender``/``loan_number`` always
    overwrite — they are the row's identity, non-empty by contract) and its
    ``MortgageStatementPayment`` children are REPLACED (deleted, then the
    new history rows inserted); an unknown fingerprint inserts a fresh row
    plus its children.
    """
    statement_date: Optional[date] = None
    if fields.statement_date:
        try:
            statement_date = date.fromisoformat(fields.statement_date)
        except ValueError:
            statement_date = None

    existing = db.scalars(
        select(MortgageStatement).where(
            MortgageStatement.source_sha256 == fingerprint
        )
    ).first()

    if existing is None:
        row = MortgageStatement(
            lender=fields.lender.strip(),
            loan_number=fields.loan_number.strip(),
            # §12.7zpq (slice B): the loan family rides the row — the
            # coercion normalized it (an unknown word degraded to the
            # "mortgage" default, so it is never empty here).
            loan_type=fields.loan_type,
            statement_date=statement_date,
            due_day=fields.due_day,
            total_payment=fields.total_payment,
            principal=fields.principal,
            interest=fields.interest,
            escrow=fields.escrow,
            remaining_balance=fields.remaining_balance,
            interest_rate_percent=fields.interest_rate_percent,
            maturity_date=_parse_date(fields.maturity_date),
            source_sha256=fingerprint,
        )
        db.add(row)
        db.flush()
    else:
        # Non-None values overwrite the existing row's fields; the row's
        # identity fields (lender/loan_number) always overwrite.
        for name in (
            "statement_date",
            "due_day",
            "total_payment",
            "principal",
            "interest",
            "escrow",
            "remaining_balance",
            "interest_rate_percent",
            "maturity_date",
        ):
            value = statement_date if name == "statement_date" else (
                _parse_date(fields.maturity_date) if name == "maturity_date"
                else getattr(fields, name)
            )
            if value is not None:
                setattr(existing, name, value)
        existing.lender = fields.lender.strip()
        existing.loan_number = fields.loan_number.strip()
        # §12.7zpq (slice B): the family always overwrites — the
        # re-commit's extraction is the latest reading.
        existing.loan_type = fields.loan_type
        existing.source_sha256 = fingerprint
        row = existing
        # REPLACE the history + activity children: the parent upsert owns
        # them (they never upsert on their own).
        db.execute(
            delete(MortgageStatementPayment).where(
                MortgageStatementPayment.statement_id == row.id
            )
        )
        db.execute(
            delete(MortgageStatementActivity).where(
                MortgageStatementActivity.statement_id == row.id
            )
        )
        db.flush()

    for history_row in fields.payment_history:
        payment_date: Optional[date] = None
        if history_row.payment_date:
            try:
                payment_date = date.fromisoformat(history_row.payment_date)
            except ValueError:
                payment_date = None
        db.add(
            MortgageStatementPayment(
                statement_id=row.id,
                payment_date=payment_date,
                principal=history_row.principal,
                interest=history_row.interest,
                escrow=history_row.escrow,
                total=history_row.total,
                ytd_interest=history_row.ytd_interest,
                ytd_principal=history_row.ytd_principal,
                ytd_escrow=history_row.ytd_escrow,
                ytd_total=history_row.ytd_total,
            )
        )
    # §12.7zxn: the Transaction Activity lines ride the same replace-on-
    # upsert contract as the history children.
    for activity_row in fields.activity_rows:
        activity_date: Optional[date] = None
        if activity_row.date:
            try:
                activity_date = date.fromisoformat(activity_row.date)
            except ValueError:
                activity_date = None
        db.add(
            MortgageStatementActivity(
                statement_id=row.id,
                activity_date=activity_date,
                description=activity_row.description,
                charges=activity_row.charges,
                payments=activity_row.payments,
            )
        )
    db.flush()
    return row.id

def list_mortgage_statements(db: Session) -> List[MortgageStatement]:
    """Mortgage statements, newest committed first."""
    stmt = select(MortgageStatement).order_by(
        MortgageStatement.created_at.desc(), MortgageStatement.id.desc()
    )
    return list(db.scalars(stmt).all())


def _clamp_day_into_month(day: int, anchor: date) -> int:
    """Clamp ``day`` into ``anchor``'s month (e.g. day 31 in February -> 28)."""
    if anchor.month == 12:
        next_month = anchor.replace(year=anchor.year + 1, month=1, day=1)
    else:
        next_month = anchor.replace(month=anchor.month + 1, day=1)
    last_day = (next_month - timedelta(days=1)).day
    return min(day, last_day)


def mortgage_schedule_suggestion(
    db: Session, statement: MortgageStatement
) -> Optional[Dict[str, object]]:
    """
    Return the suggested recurring-schedule payload for one committed
    mortgage statement, or ``None`` when it cannot seed one (currently only
    when ``total_payment`` is missing or non-positive).

    The payload keys match :class:`~api.schemas.RecurringEntryCreate`
    exactly so the frontend can POST it straight to ``POST
    /api/tracker/recurring``:

    - ``start_date``: ``due_day`` (clamped to 1..31) placed in the month of
      ``statement_date`` — or the current month when the statement date is
      missing. E.g. due day 40 clamps to the 31st.
    - ``description``: ``"<lender> mortgage"`` when the lender is non-empty,
      else ``"Mortgage payment"``.
    - ``category``: ``"Mortgage"`` (a seeded payment category; the tracker
      validates it when the schedule is created).
    - ``cadence`` ``"monthly"``, ``duration_months`` ``0`` (open-ended).
    - ``notes``: ``"Auto-filled from the {source} mortgage statement."``
      where ``source`` is the statement-date ISO string or ``"latest"``.

    ``db`` is accepted for API symmetry with the other service helpers but
    is not needed for this deterministic computation.
    """
    if statement.total_payment is None or statement.total_payment <= Decimal("0"):
        return None
    amount = money(statement.total_payment, field="total_payment")

    due_day = statement.due_day
    if statement.statement_date is not None:
        anchor = statement.statement_date
        source = anchor.isoformat()
    else:
        anchor = date.today()
        source = "latest"
    clamped_day = (
        _clamp_day_into_month(min(31, max(1, due_day)), anchor)
        if due_day is not None
        else None
    )
    start = (
        anchor.replace(day=clamped_day) if clamped_day is not None else anchor
    )

    lender = statement.lender.strip()
    description = f"{lender} mortgage" if lender else "Mortgage payment"
    return {
        "kind": "payment",
        "description": description,
        "category": "Mortgage",
        "amount": amount,
        "start_date": start,
        "duration_months": _payoff_duration_months(statement, start),
        "cadence": "monthly",
        "notes": f"Auto-filled from the {source} mortgage statement.",
    }


def _payoff_duration_months(
    statement: MortgageStatement, start: date
) -> int:
    """The remaining amortization horizon in months (0 = open-ended).

    Runs the deterministic payoff plan (balance → interest/principal
    amortization at the statement's rate) and returns the number of months
    until the balance hits zero. Returns ``0`` when the statement lacks a
    balance, rate or payment (the planner's own preconditions), so the
    suggestion degrades to open-ended instead of failing.
    """
    if (
        statement.remaining_balance is None
        or statement.total_payment is None
        or statement.interest_rate_percent is None
        or parse_decimal(statement.remaining_balance) <= Decimal("0")
        or parse_decimal(statement.total_payment) <= Decimal("0")
    ):
        return 0
    try:
        plan = mortgage_payoff_plan(statement, months=MORTGAGE_PLANNER_MAX_MONTHS)
    except ValueError:
        return 0
    points = plan.get("points") or []
    if not points:
        return 0
    # The payoff month is the last scheduled month; the horizon is the
    # month delta from the schedule's first month.
    first_month = points[0]["month"]
    last_month = points[-1]["month"]
    return _month_delta(first_month, last_month) + 1


def _month_delta(first: str, last: str) -> int:
    """Whole months between two ``YYYY-MM`` strings (last − first)."""
    first_year, first_month = (int(part) for part in first.split("-"))
    last_year, last_month = (int(part) for part in last.split("-"))
    return (last_year - first_year) * 12 + (last_month - first_month)


#: §11.9: planner horizon bounds (months).
MORTGAGE_PLANNER_MAX_MONTHS = 600
MORTGAGE_PLANNER_DEFAULT_MONTHS = 360
#: Monthly-rate quantization (12 decimal places, like the effective-rate
#: conversion in sections.py) — the rate is not money, everything else is.
_MONTHLY_RATE_SCALE = Decimal("0.000000000001")


def mortgage_payoff_plan(
    statement: MortgageStatement,
    *,
    extra_principal: Decimal = Decimal("0.00"),
    months: int = MORTGAGE_PLANNER_DEFAULT_MONTHS,
) -> Dict[str, Any]:
    """
    Deterministic month-by-month amortization of one committed statement.

    Every step: ``interest = balance × monthly_rate`` (monthly rate =
    ``interest_rate_percent / 100 / 12``, quantized to 12 decimal places);
    ``principal = payment + extra − interest`` floored at zero (an
    interest-only month when the payment does not cover the interest);
    ``balance −= principal``. The final month's principal is clamped to the
    remaining balance so the payoff never overshoots by a cent. All money
    math is Decimal with ROUND_HALF_UP to cents.

    Raises ``ValueError`` when the statement lacks a positive
    ``remaining_balance``/``total_payment`` or a non-negative
    ``interest_rate_percent`` (the planner needs all three), or when
    ``months`` is outside 1..600 or ``extra_principal`` is negative.

    The anchor month is the statement's ``statement_date`` month, else the
    current month (the same convention as ``mortgage_schedule_suggestion``);
    ``payoff_month`` is the anchor month + the payoff step index.
    """
    if months < 1 or months > MORTGAGE_PLANNER_MAX_MONTHS:
        raise ValueError(
            f"Planner months must be between 1 and {MORTGAGE_PLANNER_MAX_MONTHS}"
        )
    extra = money(extra_principal, field="extra_principal")
    if extra < Decimal("0"):
        raise ValueError("Extra principal must not be negative")
    if (
        statement.remaining_balance is None
        or parse_decimal(statement.remaining_balance, field="remaining_balance") <= Decimal("0")
    ):
        raise ValueError("The statement has no remaining balance to plan from.")
    if (
        statement.total_payment is None
        or parse_decimal(statement.total_payment, field="total_payment") <= Decimal("0")
    ):
        raise ValueError("The statement has no total payment to plan from.")
    if statement.interest_rate_percent is None:
        raise ValueError("The statement has no interest rate to plan from.")
    annual_rate = parse_decimal(
        statement.interest_rate_percent, field="interest_rate_percent"
    )
    if annual_rate < Decimal("0"):
        raise ValueError("The interest rate must not be negative.")

    balance = money(statement.remaining_balance, field="remaining_balance")
    payment = money(statement.total_payment, field="total_payment")
    monthly_rate = (annual_rate / Decimal("100") / Decimal("12")).quantize(
        _MONTHLY_RATE_SCALE, rounding=ROUND_HALF_UP
    )

    anchor = (
        statement.statement_date
        if statement.statement_date is not None
        else date.today()
    )

    points: List[Dict[str, Any]] = []
    total_interest = Decimal("0.00")
    total_principal = Decimal("0.00")
    paid_off = False
    payoff_month: Optional[str] = None
    interest_only_warned = False

    for step in range(months):
        month_index = anchor.year * 12 + (anchor.month - 1) + step + 1
        point_year, point_month0 = divmod(month_index - 1, 12)
        month_label = f"{point_year:04d}-{point_month0 + 1:02d}"

        interest = money(balance * monthly_rate, field="interest")
        if balance <= Decimal("0"):
            interest = Decimal("0.00")
        available = payment + extra
        principal = available - interest
        if principal < Decimal("0"):
            # Interest-only month: nothing goes to the balance.
            principal = Decimal("0.00")
            if not interest_only_warned:
                interest_only_warned = True
        if principal > balance:
            # The final month clamps to the remaining balance.
            principal = balance
        balance = money(balance - principal, field="balance")
        total_interest += interest
        total_principal += principal
        point_paid_off = balance <= Decimal("0")
        points.append(
            {
                "month": month_label,
                "interest": interest,
                "principal": principal,
                "extra": extra,
                "balance": balance,
                "paid_off": point_paid_off,
            }
        )
        if point_paid_off:
            paid_off = True
            payoff_month = month_label
            break

    warnings: List[str] = []
    if interest_only_warned:
        warnings.append(
            "Payment does not cover interest — no principal is paid until "
            "the balance falls below the interest cost."
        )
    if not paid_off:
        warnings.append(
            f"Not paid off within the {months}-month horizon — raise the "
            "payment, the extra principal, or the horizon."
        )

    return {
        "statement": statement,
        "monthly_rate_percent": monthly_rate,
        "scheduled_payment": payment,
        "extra_principal": extra,
        "months": months,
        "paid_off": paid_off,
        "payoff_month": payoff_month,
        "total_interest": money(total_interest, field="total_interest"),
        "total_principal": money(total_principal, field="total_principal"),
        "points": points,
        "warnings": warnings,
    }

def delete_mortgage_statement(db: Session, statement_id: int) -> bool:
    """Delete one mortgage statement row; ``False`` when missing.

    §12.7zg: the statements table was insert-only until now — the audit-row
    DELETE kept it alive (``delete_document`` only drops the
    ``document_imports`` row), so a stale statement could never leave the
    Payments views. This deletes the row itself; the user's recurring
    schedules and ledger rows survive (the schedule was seeded from the
    statement and lives on its own).
    """
    row = db.get(MortgageStatement, statement_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True
