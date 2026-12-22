"""Investable-cash advisor service (slice B, §12.7n).

Deterministic surplus computation + the one-click transfer-to-Alpaca action.

The surplus answers "how much can I invest this month?":

    projected_month_end_cash = recorded asset-account balances
                               + net flow of every recurring schedule
                                 occurrence inside the projection month
    surplus                  = max(0, projected_month_end_cash
                                  − emergency_reserve floor)

The projection month is the NEXT calendar month (the same month basis the
section forecasts and the cash-flow calendar use), so mid-month advice
targets the month the user is actually about to fund. An omlx-gated AI
suggestion (``ai.gate.ask_invest_gate``) may APPROVE the surplus, restate
it via ``suggested_amount``, or VETO the whole move; every gate failure
defaults to VETO per the fail-safe contract, so a missing LLM never
invents a deposit.

The action creates BOTH sides of the move in one commit: the bank→brokerage
transfer pair (two ``Transaction`` legs + one ``Transfer`` row, following
the ``pair_legs`` sign conventions — the outflow/from leg is the negative
one) and the ledger deposit (``ledger.record_deposit`` at the broker's VOO
price, with the ``SIMULATED_PRICES`` fallback for offline/paper mode).
Money is ``Decimal`` (ROUND_HALF_UP) end to end; floats never enter.
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import Account, Transaction, Transfer
from api.schemas import (
    AccountCreate,
    InvestAdviceResponse,
    InvestAdviceReserveRow,
    InvestTransferRequest,
    InvestTransferResponse,
)
from api.services import accounts as accounts_service
from api.services import ledger as ledger_service
from api.services.sections import (
    _CADENCE_MONTHS,
    get_section_settings,
)

logger = logging.getLogger(__name__)

ZERO = Decimal("0.00")

#: The advisor's projection month is always next month (the same basis the
#: section forecasts and the cash-flow calendar use); kept as a named
#: constant so a future "this month" variant has one place to change.
PROJECTION_MONTH_OFFSET = 1

#: The transfer category every pair leg uses (seeded as ``is_transfer``).
TRANSFER_CATEGORY = "Transfers"

#: Deterministic transfer descriptions (also the Transfer row's note).
OUTFLOW_DESCRIPTION = "Transfer to investment account"
INFLOW_DESCRIPTION = "Transfer from bank account"


# ---------------------------------------------------------------------------
# Deterministic surplus
# ---------------------------------------------------------------------------


def _month_index(moment: date) -> int:
    """Whole-month index used by the cadence/occurrence math."""
    return moment.year * 12 + moment.month - 1


def _next_month(today: Optional[date] = None) -> date:
    """The first day of the month after ``today`` (default: this month)."""
    base = today or date.today()
    year, month = base.year, base.month + 1
    if month > 12:
        year, month = year + 1, 1
    return date(year, month, 1)


def _occurs_in_month(
    entry: Any,
    month_index: int,
) -> bool:
    """True when the schedule pays on its own day inside the target month.

    Mirrors the cash-flow calendar's occurrence semantics: whole-month
    offsets from the schedule's start month, cadence steps (monthly/
    quarterly/annual), the ``one_time`` start-month-only rule and the
    ``duration_months`` cut-off. A schedule that starts in a LATER month
    never fires (a negative offset skips). The projection month IS the
    occurrence month for offset >= 0, so the schedule's day (clamped to the
    month length) always lands inside it.
    """
    raw_start = entry.start_date
    start = raw_start.date() if isinstance(raw_start, datetime) else raw_start
    start_index = _month_index(start)
    offset = month_index - start_index
    if offset < 0:
        return False
    cadence = str(getattr(entry, "cadence", None) or "monthly")
    if cadence == "one_time":
        return offset == 0
    step = _CADENCE_MONTHS.get(cadence)
    if step is None:
        raise ValueError(f"Unknown recurring cadence: {cadence}")
    if offset % step != 0:
        return False
    duration = int(getattr(entry, "duration_months", 0) or 0)
    if duration > 0 and offset >= duration:
        return False
    return True


def _scheduled_net(db: Session, month: date) -> Decimal:
    """Net flow of every recurring schedule occurrence inside ``month``.

    Income entries add ``+amount`` and payment entries subtract ``-amount``
    (amounts are stored positive). Deterministic and Decimal-only.
    """
    from api.services import tracker as tracker_service

    month_index = _month_index(month)
    net = ZERO
    for kind in ("income", "payment"):
        entries = tracker_service.list_recurring_entries(db, kind)
        sign = Decimal("1") if kind == "income" else Decimal("-1")
        for entry in entries:
            if not _occurs_in_month(entry, month_index):
                continue
            amount = money(parse_decimal(entry.amount, field="recurring.amount"))
            net = money(net + sign * amount)
    return net


def invest_advice(db: Session) -> InvestAdviceResponse:
    """The deterministic investable-cash proposal plus the AI gate verdict.

    ``ai_approved`` is True only when the gate approved; a VETO (including
    every fail-safe error) keeps ``recommended_amount`` at the deterministic
    surplus for display but tells the UI the move is not sanctioned. When
    the gate approves WITHOUT a restatement the surplus stands; a restated
    ``suggested_amount`` replaces it (clamped to the surplus and quantized
    to cents — the gate may express an opinion, not a debt).
    """
    settings = get_section_settings(db, "investments")
    emergency_reserve = money(
        parse_decimal(settings.emergency_reserve, field="emergency_reserve")
    )

    cash = accounts_service.cash_position(db)
    current_cash = money(cash.total, field="current_cash")

    month = _next_month()
    scheduled_net = _scheduled_net(db, month)
    projected = money(current_cash + scheduled_net, field="projected")
    surplus = money(
        max(ZERO, projected - emergency_reserve), field="surplus"
    )

    recommended = surplus
    ai_approved = False
    ai_reason = ""
    if surplus > ZERO:
        verdict = _ask_ai_gate(db, month, current_cash, scheduled_net, surplus, emergency_reserve)
        ai_approved = verdict.decision == "APPROVE"
        ai_reason = verdict.reason
        if ai_approved and verdict.suggested_amount is not None:
            restated = money(
                parse_decimal(
                    verdict.suggested_amount, field="suggested_amount"
                )
            )
            # The gate may restate within the surplus, never beyond it.
            recommended = money(
                min(restated, surplus) if restated > ZERO else ZERO,
                field="recommended",
            )

    balances = [
        InvestAdviceReserveRow(
            account_id=row.account_id,
            label=row.label,
            display_name=row.display_name,
            institution=row.institution,
            kind=row.kind,
            balance=row.balance,
        )
        for row in cash.rows
    ]
    return InvestAdviceResponse(
        projection_month=f"{month.year:04d}-{month.month:02d}",
        current_cash=current_cash,
        balances=balances,
        scheduled_net=scheduled_net,
        projected_month_end_cash=projected,
        emergency_reserve=emergency_reserve,
        surplus=surplus,
        recommended_amount=recommended,
        ai_approved=ai_approved,
        ai_reason=ai_reason,
    )


def _ask_ai_gate(
    db: Session,
    month: date,
    current_cash: Decimal,
    scheduled_net: Decimal,
    surplus: Decimal,
    emergency_reserve: Decimal,
) -> Any:
    """Run the omlx invest gate on the surplus; VETO on any failure.

    The ``ai`` package is imported lazily inside the call so this service
    stays LLM-free at import time (the same convention
    ``api/services/documents.py`` follows). The model/timeout come from
    ``Settings`` like every other LLM call.
    """
    from ai import gate as ai_gate  # lazy: keeps this module LLM-free on import
    from api.config import get_settings

    settings = get_settings()
    summary_lines = [
        f"Projection month: {month.year:04d}-{month.month:02d}",
        f"Recorded cash across asset accounts: {current_cash}",
        f"Net scheduled income/payments next month: {scheduled_net}",
        f"Projected month-end cash: {money(current_cash + scheduled_net)}",
        f"Emergency-reserve floor: {emergency_reserve}",
        f"Deterministic surplus to invest: {surplus}",
    ]
    return ai_gate.ask_invest_gate(
        "\n".join(summary_lines),
        model=settings.llm_model,
        timeout=settings.llm_timeout,
    )


# ---------------------------------------------------------------------------
# One-click transfer-to-Alpaca action
# ---------------------------------------------------------------------------


def _find_or_create_investment_account(
    db: Session, institution: str, label: str
) -> Account:
    """The brokerage account, matched by normalized (institution, label).

    Reuses :func:`accounts_service.find_account` with an EMPTY account
    number (the broker account carries no statement-parsed number), so
    repeated clicks reuse the same row instead of stacking duplicates.
    """
    existing = accounts_service.find_account(db, institution, "")
    if existing is not None:
        return existing
    return accounts_service.create_account(
        db,
        AccountCreate(
            institution=institution,
            kind="investment",
            account_number="",
            label=label,
            is_asset=True,
        ),
    )


def invest(
    db: Session,
    payload: InvestTransferRequest,
    cfg: Optional[Dict[str, Any]] = None,
) -> InvestTransferResponse:
    """One click: move ``amount`` bank→brokerage AND record the deposit.

    Creates the two transfer legs + the ``Transfer`` row (the outflow/from
    leg is the negative one, per the ``pair_legs`` conventions) and records
    the ledger deposit at the broker's VOO price. The broker price comes
    from ``core.broker.get_broker`` over a ``_broker_cfg``-style dict, so
    offline/paper mode falls back to ``SIMULATED_PRICES`` instead of the
    arbitrary 100.00; an explicit ``payload.voo_price`` always wins.

    ``ValueError`` on a missing account, a non-positive amount or an
    unpriceable VOO; ``AccountNotFoundError`` when ``from_account_id``
    does not exist. Everything lands in ONE commit so a failure leaves no
    half-built transfer.
    """
    amount = money(parse_decimal(payload.amount, field="amount"))
    if amount <= ZERO:
        raise ValueError("Invest amount must be positive")

    from_account = db.get(Account, payload.from_account_id)
    if from_account is None:
        raise accounts_service.AccountNotFoundError("Account not found")

    to_account = _find_or_create_investment_account(
        db,
        accounts_service._collapse(payload.to_institution),
        accounts_service._collapse(payload.to_label),
    )

    voo_price = _resolve_voo_price(payload.voo_price, cfg)

    timestamp = datetime.now().isoformat(timespec="seconds")
    outflow = Transaction(
        date=datetime.fromisoformat(timestamp),
        description=OUTFLOW_DESCRIPTION,
        amount=-amount,
        category=TRANSFER_CATEGORY,
        account_id=from_account.id,
        source="Invest advisor",
    )
    inflow = Transaction(
        date=datetime.fromisoformat(timestamp),
        description=INFLOW_DESCRIPTION,
        amount=amount,
        category=TRANSFER_CATEGORY,
        account_id=to_account.id,
        source="Invest advisor",
    )
    db.add(outflow)
    db.add(inflow)
    db.flush()
    transfer_ids = _pair_two_legs(db, outflow, inflow, amount)
    db.commit()

    recorded = ledger_service.record_deposit(
        db,
        amount,
        voo_price,
        timestamp,
        f"invest_{transfer_ids[0]}",
    )
    db.commit()
    return InvestTransferResponse(
        transfer_id=transfer_ids[0],
        from_account_id=from_account.id,
        to_account_id=to_account.id,
        amount=amount,
        voo_price=voo_price,
        recorded=recorded,
        message="Investment recorded"
        if recorded
        else "Investment already recorded",
    )


def _pair_two_legs(
    db: Session,
    outflow: Transaction,
    inflow: Transaction,
    amount: Decimal,
) -> List[int]:
    """Create the ``Transfer`` row and stamp both legs (one commit unit).

    The legs were built with the outflow negative, so the pairing is exact
    — no grouping needed — but the stamping follows ``pair_legs``: the
    negative leg is ``from``/``outflow``, the positive leg is ``to``/
    ``inflow``.
    """
    transfer = Transfer(
        from_account_id=outflow.account_id,
        to_account_id=inflow.account_id,
        amount=amount,
        transfer_date=outflow.date,
        note=OUTFLOW_DESCRIPTION,
    )
    db.add(transfer)
    db.flush()
    outflow.transfer_pair_id = transfer.id
    inflow.transfer_pair_id = transfer.id
    outflow.direction = "outflow"
    inflow.direction = "inflow"
    return [transfer.id]


def _resolve_voo_price(
    override: Optional[Decimal], cfg: Optional[Dict[str, Any]]
) -> Decimal:
    """The broker's VOO price, falling back to the simulated table.

    An explicit override wins. Otherwise ``core.broker.get_broker`` over a
    ``_broker_cfg``-style dict: in paper/off mode without Alpaca credentials
    the broker is a ``SimulationBroker`` seeded with ``SIMULATED_PRICES``
    (VOO 540.00), so the deposit never records at the arbitrary 100.00.
    """
    if override is not None:
        price = money(parse_decimal(override, field="voo_price"))
        if price <= ZERO:
            raise ValueError("VOO price must be positive")
        return price

    from core.broker import get_broker

    config = dict(cfg or {})
    mode = str(config.get("trading_mode", "") or "paper").lower()
    config["trading_mode"] = mode
    if mode != "live" and not ledger_service._has_alpaca_keys(config):
        config["prices"] = dict(ledger_service.SIMULATED_PRICES)
    try:
        broker = get_broker(config)
        return money(parse_decimal(broker.price("VOO"), field="voo_price"))
    except Exception as exc:
        raise ValueError(
            f"Cannot determine VOO price ({exc}); supply voo_price"
        ) from exc