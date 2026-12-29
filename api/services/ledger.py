"""PostgreSQL/SQLAlchemy ledger services using strict Decimal math."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Mapping, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from api.database import money, parse_decimal
from api.models import (
    KVState,
    LedgerEntry,
    Position,
    RefRegistry,
    WashLock,
)
from core.ledger import TAX_RATE, WASH_SALE_DAYS

CENT = Decimal("0.01")
ZERO = Decimal("0.00")

TRADING_MODES = ("paper", "live", "off")


# ---------------------------------------------------------------------------
# State / cash / bucket helpers
# ---------------------------------------------------------------------------


def get_state(db: Session, key: str) -> str:
    row = db.get(KVState, key)
    return row.value if row is not None and row.value is not None else ""


def set_state(db: Session, key: str, value: str) -> None:
    if not isinstance(key, str) or not key:
        raise ValueError("state key must be a non-empty string")
    row = db.get(KVState, key)
    if row is None:
        db.add(KVState(key=key, value=str(value)))
    else:
        row.value = str(value)


def _state_decimal(db: Session, key: str, default: Decimal = ZERO) -> Decimal:
    raw = get_state(db, key).strip()
    if not raw:
        return default
    return parse_decimal(raw, field=f"kv_state.{key}")


def get_position(db: Session, ticker: str, engine: str) -> Optional[Position]:
    return db.get(Position, (ticker, engine))


def get_trading_mode(db: Session) -> str:
    """Return the persisted trading mode, defaulting to paper."""
    mode = get_state(db, "trading_mode").strip().lower()
    return mode if mode in TRADING_MODES else "paper"


def set_trading_mode(db: Session, mode: str) -> str:
    normalized = str(mode).strip().lower()
    if normalized not in TRADING_MODES:
        raise ValueError(f"Trading mode must be one of {', '.join(TRADING_MODES)}")
    set_state(db, "trading_mode", normalized)
    db.commit()
    return normalized


def reset_ledger(db: Session) -> None:
    """Zero the engine: drop ledger rows, positions, wash locks and refs.

    Section settings, income/payment transactions and recurring schedules are
    intentionally preserved. `virtual_cap` resets to zero. §12.7zzz13:
    `tax_sgov_basis` (the swept-escrow record) resets with it — the ledger
    the escrow was swept FROM is gone, so a stale basis would overstate the
    swept half of the tax estimate forever.
    """
    for model in (LedgerEntry, Position, WashLock, RefRegistry):
        db.query(model).delete()
    set_state(db, "virtual_cap", str(ZERO))
    set_state(db, "tax_sgov_basis", str(ZERO))
    db.commit()


def get_engine_cash(db: Session, engine: str) -> Decimal:
    inflows = select(LedgerEntry.usd).where(
        LedgerEntry.engine == engine,
        LedgerEntry.kind.in_(("DEPOSIT", "DIVIDEND", "SELL")),
    )
    outflows = select(LedgerEntry.usd).where(
        LedgerEntry.engine == engine,
        LedgerEntry.kind.in_(("BUY", "PAYOUT")),
    )
    total = ZERO
    for value in db.scalars(inflows):
        total += parse_decimal(value, field="ledger.usd")
    for value in db.scalars(outflows):
        total -= parse_decimal(value, field="ledger.usd")
    return total.quantize(CENT, rounding=ROUND_HALF_UP)


def _sum_ledger(db: Session, kind: str, column: Any) -> Decimal:
    if column not in (LedgerEntry.usd, LedgerEntry.pnl, LedgerEntry.shares):
        raise ValueError("invalid ledger column")
    rows = db.scalars(select(column).where(LedgerEntry.kind == kind))
    total = ZERO
    for value in rows:
        if value is not None:
            total += parse_decimal(value, field="ledger.value")
    return total


def _tax_buckets(db: Session, tax_rate: Decimal = TAX_RATE) -> Dict[str, Decimal]:
    rate = parse_decimal(tax_rate, field="tax_rate")
    if rate < ZERO or rate > Decimal("1"):
        raise ValueError("tax_rate must be between 0 and 1")

    principal = _sum_ledger(db, "DEPOSIT", LedgerEntry.usd)
    sell_pnl = _sum_ledger(db, "SELL", LedgerEntry.pnl)
    dividend_usd = _sum_ledger(db, "DIVIDEND", LedgerEntry.usd)
    payout_usd = _sum_ledger(db, "PAYOUT", LedgerEntry.usd)

    net_taxable = sell_pnl + dividend_usd
    tax_escrow = max(ZERO, money(net_taxable * rate, field="tax_escrow"))
    safe_to_pocket = max(
        ZERO, money(net_taxable - tax_escrow - payout_usd, field="safe_to_pocket")
    )
    return {
        "principal": money(principal, field="principal"),
        "net_taxable": money(net_taxable, field="net_taxable"),
        "tax_escrow": tax_escrow,
        "safe_to_pocket": safe_to_pocket,
    }


def get_buckets(
    db: Session,
    prices: Mapping[str, Decimal],
    tax_rate: Decimal = TAX_RATE,
) -> Dict[str, Decimal]:
    buckets = _tax_buckets(db, tax_rate)
    unrealized = ZERO
    for position in db.scalars(select(Position)).all():
        shares = parse_decimal(position.shares, field="positions.shares")
        basis = parse_decimal(position.basis, field="positions.basis")
        if position.ticker in prices:
            current_price = parse_decimal(
                prices[position.ticker], field=f"price.{position.ticker}"
            )
        elif shares != ZERO:
            current_price = basis / shares
        else:
            current_price = ZERO
        unrealized += (current_price * shares) - basis
    buckets["unrealized"] = money(unrealized, field="unrealized")
    return buckets


# ---------------------------------------------------------------------------
# Ledger mutations (idempotent by ref_id)
# ---------------------------------------------------------------------------


def _claim_ref(db: Session, ref_id: str, ts: str) -> bool:
    """Return False when ref_id already exists, else reserve it in the tx."""
    if not ref_id:
        raise ValueError("ref_id must not be empty")
    if db.get(RefRegistry, ref_id) is not None:
        return False
    db.add(RefRegistry(ref_id=ref_id, ts=ts))
    db.flush()
    return True


DEFAULT_SPLITS: Dict[str, Decimal] = {
    "core": Decimal("0.65"),
    "radar": Decimal("0.20"),
    "shield": Decimal("0.15"),
}


def _effective_splits(
    splits: Optional[Mapping[str, Decimal]]
) -> Dict[str, Decimal]:
    """
    Validate and normalize an engine splits mapping.

    Unknown engines are rejected; weights must be non-negative and sum to
    1.0 (within tolerance). ``None`` falls back to the default 65/20/15.
    """
    if splits is None:
        return dict(DEFAULT_SPLITS)
    cleaned: Dict[str, Decimal] = {}
    for raw_engine, raw_weight in splits.items():
        engine = str(raw_engine).strip().lower()
        if engine not in {"core", "radar", "shield", "income"}:
            raise ValueError(f"Unknown engine split: {raw_engine}")
        weight = parse_decimal(raw_weight, field=f"splits.{engine}")
        if weight < ZERO:
            raise ValueError("Engine split weights must be non-negative")
        cleaned[engine] = weight
    total = sum(cleaned.values(), ZERO)
    if abs(total - Decimal("1")) > Decimal("0.0001"):
        raise ValueError("Engine split weights must sum to 1.0")
    return cleaned


def record_deposit(
    db: Session,
    amount: Decimal,
    voo_price: Decimal,
    ts: str,
    ref_id: str,
    *,
    splits: Optional[Mapping[str, Decimal]] = None,
) -> bool:
    amount = money(parse_decimal(amount, field="amount"), field="amount")
    voo_price = parse_decimal(voo_price, field="voo_price")
    if amount <= ZERO:
        raise ValueError("Deposit amount must be positive")
    if voo_price <= ZERO:
        raise ValueError("VOO price must be positive")

    split_map = _effective_splits(splits)
    engine_amounts: List[Tuple[str, Decimal]] = []
    assigned = ZERO
    for engine in ("radar", "shield", "income"):
        pct = split_map.get(engine, ZERO)
        engine_amount = money(amount * pct, field=f"{engine}_amount")
        engine_amounts.append((engine, engine_amount))
        assigned += engine_amount
    core_amount = money(amount - assigned, field="core_amount")
    engine_amounts.append(("core", core_amount))

    if db.get(RefRegistry, ref_id) is not None:
        return False

    try:
        if not _claim_ref(db, ref_id, ts):
            return False
        for engine, engine_amount in engine_amounts:
            db.add(
                LedgerEntry(
                    ts=ts,
                    kind="DEPOSIT",
                    ticker="",
                    engine=engine,
                    usd=engine_amount,
                    shares=ZERO,
                    pnl=ZERO,
                    ref_id=f"{ref_id}:{engine}",
                )
            )
        db.add(
            LedgerEntry(
                ts=ts,
                kind="SHADOW_VOO",
                ticker="VOO",
                engine="core",
                usd=core_amount,
                shares=core_amount / voo_price,
                pnl=ZERO,
                ref_id=f"{ref_id}:shadow",
            )
        )
        current_cap = _state_decimal(db, "virtual_cap")
        set_state(db, "virtual_cap", str(money(current_cap + amount)))
        db.commit()
    except IntegrityError:
        db.rollback()
        return False
    except Exception:
        db.rollback()
        raise
    return True


def can_buy(
    db: Session,
    ticker: str,
    engine: str,
    usd: Decimal,
    settled_cash: Decimal,
    today: date,
) -> Tuple[bool, str]:
    usd = parse_decimal(usd, field="usd")
    settled_cash = parse_decimal(settled_cash, field="settled_cash")
    if usd <= ZERO:
        return False, "Buy amount must be positive"
    if get_state(db, "paused").strip().lower() == "true":
        return False, "System is currently paused"

    lock = db.get(WashLock, ticker)
    if lock is not None:
        try:
            unlock_date = date.fromisoformat(lock.unlock_date)
        except (TypeError, ValueError):
            unlock_date = None
        if unlock_date is not None and today < unlock_date:
            return (
                False,
                f"Wash-sale lockout for {ticker} active until {unlock_date.isoformat()}",
            )

    engine_cash = get_engine_cash(db, engine)
    if engine_cash < usd:
        return (
            False,
            f"Insufficient cash in engine {engine}: available {engine_cash}, needed {usd}",
        )
    if settled_cash < usd:
        return (
            False,
            f"Insufficient settled cash: available {settled_cash}, needed {usd}",
        )
    return True, "OK"


def record_buy(
    db: Session,
    ticker: str,
    engine: str,
    usd: Decimal,
    shares: Decimal,
    price: Decimal,
    ts: str,
    ref_id: str,
) -> bool:
    usd = money(parse_decimal(usd, field="usd"), field="usd")
    shares = parse_decimal(shares, field="shares")
    price = parse_decimal(price, field="price")
    if usd <= ZERO or shares <= ZERO or price <= ZERO:
        raise ValueError("Buy amount, shares and price must be positive")
    if db.get(RefRegistry, ref_id) is not None:
        return False

    try:
        if not _claim_ref(db, ref_id, ts):
            return False
        db.add(
            LedgerEntry(
                ts=ts,
                kind="BUY",
                ticker=ticker,
                engine=engine,
                usd=usd,
                shares=shares,
                pnl=ZERO,
                ref_id=ref_id,
            )
        )
        position = db.execute(
            select(Position)
            .where(Position.ticker == ticker, Position.engine == engine)
            .with_for_update()
        ).scalar_one_or_none()
        if position is None:
            db.add(
                Position(
                    ticker=ticker,
                    engine=engine,
                    shares=shares,
                    basis=usd,
                    stop_price=ZERO,
                )
            )
        else:
            position.shares = parse_decimal(position.shares) + shares
            position.basis = money(parse_decimal(position.basis) + usd, field="basis")
        db.commit()
    except IntegrityError:
        db.rollback()
        return False
    except Exception:
        db.rollback()
        raise
    return True


def _parse_date(ts: str) -> date:
    try:
        return datetime.fromisoformat(ts).date()
    except ValueError:
        try:
            return date.fromisoformat(ts[:10])
        except ValueError as exc:
            raise ValueError(f"Invalid timestamp: {ts!r}") from exc


def record_sell(
    db: Session,
    ticker: str,
    engine: str,
    usd: Decimal,
    shares: Decimal,
    price: Decimal,
    ts: str,
    ref_id: str,
) -> bool:
    usd = money(parse_decimal(usd, field="usd"), field="usd")
    shares = parse_decimal(shares, field="shares")
    price = parse_decimal(price, field="price")
    if usd < ZERO or shares <= ZERO or price <= ZERO:
        raise ValueError("Sell shares and price must be positive")
    if db.get(RefRegistry, ref_id) is not None:
        return False

    try:
        if not _claim_ref(db, ref_id, ts):
            return False
        position = db.execute(
            select(Position)
            .where(Position.ticker == ticker, Position.engine == engine)
            .with_for_update()
        ).scalar_one_or_none()
        if position is None:
            raise ValueError(f"No existing position for {ticker} in engine {engine}")
        old_shares = parse_decimal(position.shares)
        old_basis = parse_decimal(position.basis)
        if old_shares <= ZERO:
            raise ValueError(f"Position for {ticker} in {engine} has no shares")
        if shares > old_shares:
            raise ValueError(
                f"Cannot sell {shares} shares of {ticker}; only {old_shares} held"
            )

        sold_ratio = shares / old_shares
        cost_basis = money(old_basis * sold_ratio, field="cost_basis")
        pnl = money(usd - cost_basis, field="pnl")
        db.add(
            LedgerEntry(
                ts=ts,
                kind="SELL",
                ticker=ticker,
                engine=engine,
                usd=usd,
                shares=shares,
                pnl=pnl,
                ref_id=ref_id,
            )
        )
        if pnl < ZERO:
            unlock_date = _parse_date(ts) + timedelta(days=WASH_SALE_DAYS)
            existing = db.get(WashLock, ticker)
            if existing is not None:
                try:
                    existing_date = date.fromisoformat(existing.unlock_date)
                except ValueError:
                    existing_date = None
                if existing_date is not None and existing_date > unlock_date:
                    unlock_date = existing_date
                existing.unlock_date = unlock_date.isoformat()
            else:
                db.add(WashLock(ticker=ticker, unlock_date=unlock_date.isoformat()))

        remaining_shares = old_shares - shares
        if remaining_shares <= ZERO:
            db.delete(position)
        else:
            remaining_basis = money(old_basis - cost_basis, field="remaining_basis")
            position.shares = remaining_shares
            position.basis = remaining_basis
        db.commit()
    except IntegrityError:
        db.rollback()
        return False
    except Exception:
        db.rollback()
        raise
    return True


def record_dividend(
    db: Session, ticker: str, engine: str, usd: Decimal, ts: str, ref_id: str
) -> bool:
    usd = money(parse_decimal(usd, field="usd"), field="usd")
    if usd <= ZERO:
        raise ValueError("Dividend amount must be positive")
    if db.get(RefRegistry, ref_id) is not None:
        return False
    try:
        if not _claim_ref(db, ref_id, ts):
            return False
        db.add(
            LedgerEntry(
                ts=ts,
                kind="DIVIDEND",
                ticker=ticker,
                engine=engine,
                usd=usd,
                shares=ZERO,
                pnl=ZERO,
                ref_id=ref_id,
            )
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        return False
    except Exception:
        db.rollback()
        raise
    return True


def record_payout(
    db: Session,
    amount: Decimal,
    ts: str,
    ref_id: str,
    *,
    tax_rate: Decimal = TAX_RATE,
) -> bool:
    amount = money(parse_decimal(amount, field="amount"), field="amount")
    if amount <= ZERO:
        raise ValueError("Payout amount must be positive")
    if db.get(RefRegistry, ref_id) is not None:
        return False
    safe_to_pocket = _tax_buckets(db, tax_rate)["safe_to_pocket"]
    if amount > safe_to_pocket:
        raise ValueError(
            f"Payout amount ({amount}) exceeds safe_to_pocket ({safe_to_pocket})"
        )
    try:
        if not _claim_ref(db, ref_id, ts):
            return False
        db.add(
            LedgerEntry(
                ts=ts,
                kind="PAYOUT",
                ticker="",
                engine="core",
                usd=amount,
                shares=ZERO,
                pnl=ZERO,
                ref_id=ref_id,
            )
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        return False
    except Exception:
        db.rollback()
        raise
    return True


# ---------------------------------------------------------------------------
# Scorecard and dashboard aggregation
# ---------------------------------------------------------------------------


def _monthly_series(
    db: Session, voo_price: Decimal, expected_annual: Decimal, tax_rate: Decimal
) -> List[Dict[str, Any]]:
    entries = db.scalars(
        select(LedgerEntry).order_by(LedgerEntry.ts, LedgerEntry.id)
    ).all()
    by_month: Dict[str, Dict[str, Decimal]] = {}
    for entry in entries:
        if not entry.ts or len(entry.ts) < 7:
            continue
        month = entry.ts[:7]
        bucket = by_month.setdefault(
            month,
            {
                "deposit": ZERO,
                "pnl": ZERO,
                "dividend": ZERO,
                "payout": ZERO,
                "shadow_shares": ZERO,
            },
        )
        if entry.kind == "DEPOSIT":
            bucket["deposit"] += parse_decimal(entry.usd)
        elif entry.kind == "SELL":
            bucket["pnl"] += parse_decimal(entry.pnl)
        elif entry.kind == "DIVIDEND":
            bucket["dividend"] += parse_decimal(entry.usd)
        elif entry.kind == "PAYOUT":
            bucket["payout"] += parse_decimal(entry.usd)
        elif entry.kind == "SHADOW_VOO":
            bucket["shadow_shares"] += parse_decimal(entry.shares)

    series: List[Dict[str, Any]] = []
    cumulative_principal = ZERO
    cumulative_pnl = ZERO
    cumulative_dividend = ZERO
    cumulative_payout = ZERO
    cumulative_shadow_shares = ZERO
    monthly_rate = expected_annual / Decimal("12")
    after_tax_factor = Decimal("1") - tax_rate

    for index, month in enumerate(sorted(by_month.keys()), start=1):
        bucket = by_month[month]
        cumulative_principal += bucket["deposit"]
        cumulative_pnl += bucket["pnl"]
        cumulative_dividend += bucket["dividend"]
        cumulative_payout += bucket["payout"]
        cumulative_shadow_shares += bucket["shadow_shares"]

        expected_target = (
            cumulative_principal * (Decimal("1") + monthly_rate * Decimal(index))
        ).quantize(CENT, rounding=ROUND_HALF_UP)
        actual_after_tax_net = (
            cumulative_principal
            + (cumulative_pnl + cumulative_dividend) * after_tax_factor
            - cumulative_payout
        ).quantize(CENT, rounding=ROUND_HALF_UP)
        blind_voo = (cumulative_shadow_shares * voo_price).quantize(
            CENT, rounding=ROUND_HALF_UP
        )
        series.append(
            {
                "month": month,
                "principal_floor": cumulative_principal.quantize(
                    CENT, rounding=ROUND_HALF_UP
                ),
                "expected_target": expected_target,
                "blind_voo": blind_voo,
                "actual_after_tax_net": actual_after_tax_net,
            }
        )
    return series


def build_scorecard(
    db: Session,
    prices: Mapping[str, Decimal],
    expected_annual: Decimal = Decimal("0.10"),
    tax_rate: Decimal = TAX_RATE,
) -> Dict[str, Any]:
    expected_annual = parse_decimal(expected_annual, field="expected_annual_return")
    tax_rate = parse_decimal(tax_rate, field="tax_rate")
    buckets = get_buckets(db, prices, tax_rate=tax_rate)
    voo_price = parse_decimal(prices.get("VOO", ZERO), field="price.VOO")
    actual_net = money(
        buckets["principal"] + buckets["unrealized"] + buckets["safe_to_pocket"],
        field="actual_net",
    )
    monthly = _monthly_series(db, voo_price, expected_annual, tax_rate)

    exit_signal: Optional[str] = None
    verdict = "GREEN LIGHT"
    if len(monthly) >= 3:
        recent = monthly[-3:]
        if all(
            item["actual_after_tax_net"] >= item["expected_target"]
            for item in recent
        ):
            exit_signal = "SCALE_UP"
            verdict = "RED LIGHT"
    if len(monthly) >= 6 and exit_signal is None:
        blind_voo_control = monthly[-1]["blind_voo"]
        if blind_voo_control > ZERO and actual_net < blind_voo_control * Decimal("0.98"):
            exit_signal = "SIMPLIFY_TO_VOO"
            verdict = "RED LIGHT"
    if monthly and exit_signal is None:
        regime = get_state(db, "regime") or "BULL"
        principal_floor = monthly[-1]["principal_floor"]
        if regime == "BULL" and principal_floor > ZERO:
            drop = ((principal_floor - actual_net) / principal_floor) * Decimal("100")
            if drop > Decimal("8.0"):
                exit_signal = "EXIT_PAUSE"
                verdict = "RED LIGHT"

    return {
        "verdict": verdict,
        "exit_signal": exit_signal,
        "actual_net": actual_net,
        "blind_voo": monthly[-1]["blind_voo"] if monthly else ZERO,
        "monthly": monthly,
    }


def _resolve_prices(
    db: Session, cfg: Dict[str, Any]
) -> Tuple[Dict[str, Decimal], List[str]]:
    prices: Dict[str, Decimal] = {}
    warnings: List[str] = []
    tickers = set(db.scalars(select(Position.ticker)).all()) | {"VOO"}
    try:
        from core.broker import get_broker

        broker = get_broker(cfg)
    except Exception as exc:  # broker initialization failure must not kill dashboard
        return prices, [f"Market data unavailable: {exc}"]
    for ticker in sorted(tickers):
        try:
            prices[ticker] = parse_decimal(
                broker.price(ticker), field=f"price.{ticker}"
            )
        except Exception as exc:
            warnings.append(f"No price for {ticker}: {exc}")
    return prices, warnings


# Deterministic fallback prices for paper/off mode without Alpaca credentials
# so positions are never valued at an arbitrary simulated 100.00.
SIMULATED_PRICES: Mapping[str, Decimal] = {
    "VOO": Decimal("540.00"),
    "QQQ": Decimal("480.00"),
    "SPY": Decimal("580.00"),
    "SGOV": Decimal("100.50"),
}


def _has_alpaca_keys(cfg: Optional[Mapping[str, Any]] = None) -> bool:
    """True when Alpaca credentials exist in the env or the runtime config."""
    import os

    if os.getenv("ALPACA_API_KEY") and os.getenv("ALPACA_SECRET_KEY"):
        return True
    if cfg is not None:
        return bool(cfg.get("alpaca_api_key") and cfg.get("alpaca_secret_key"))
    return False


def _broker_cfg(cfg: Mapping[str, Any], mode: str) -> Dict[str, Any]:
    """Build the broker config dict, injecting simulated prices when offline."""
    broker_cfg: Dict[str, Any] = dict(cfg)
    broker_cfg["trading_mode"] = mode
    if mode != "live" and not _has_alpaca_keys(cfg):
        broker_cfg["prices"] = dict(SIMULATED_PRICES)
    return broker_cfg


def get_dashboard_data(db: Session, cfg: Dict[str, Any]) -> Dict[str, Any]:
    mode = get_trading_mode(db)
    tax_rate = parse_decimal(cfg.get("tax_rate", TAX_RATE), field="tax_rate")
    prices, price_warnings = _resolve_prices(db, _broker_cfg(cfg, mode))

    buckets = get_buckets(db, prices, tax_rate=tax_rate)
    scorecard = build_scorecard(
        db,
        prices,
        parse_decimal(
            cfg.get("expected_annual_return", Decimal("0.10")),
            field="expected_annual_return",
        ),
        tax_rate,
    )

    positions: List[Dict[str, Any]] = []
    for position in db.scalars(
        select(Position).order_by(Position.engine, Position.ticker)
    ).all():
        shares = parse_decimal(position.shares)
        basis = parse_decimal(position.basis)
        price = prices.get(position.ticker)
        current_value = (
            money(price * shares, field="current_value") if price is not None else None
        )
        unrealized = (
            money(current_value - basis, field="unrealized")
            if current_value is not None
            else None
        )
        positions.append(
            {
                "ticker": position.ticker,
                "engine": position.engine,
                "shares": shares,
                "basis": basis,
                "stop_price": position.stop_price,
                "price": price,
                "current_value": current_value,
                "unrealized": unrealized,
            }
        )

    engine_balances = [
        {"engine": engine, "cash": get_engine_cash(db, engine)}
        for engine in ("core", "radar", "shield", "income")
    ]

    today = date.today()
    wash_locks: List[Dict[str, Any]] = []
    for lock in db.scalars(select(WashLock).order_by(WashLock.unlock_date)).all():
        try:
            active = today < date.fromisoformat(lock.unlock_date)
        except ValueError:
            active = False
        wash_locks.append(
            {"ticker": lock.ticker, "unlock_date": lock.unlock_date, "active": active}
        )

    recent = db.scalars(
        select(LedgerEntry).order_by(LedgerEntry.id.desc()).limit(25)
    ).all()
    recent_ledger = [
        {
            "id": entry.id,
            "ts": entry.ts,
            "kind": entry.kind,
            "ticker": entry.ticker,
            "engine": entry.engine,
            "usd": parse_decimal(entry.usd),
            "shares": parse_decimal(entry.shares),
            "pnl": parse_decimal(entry.pnl),
            "ref_id": entry.ref_id,
        }
        for entry in recent
    ]

    return {
        "mode": mode,
        "paused": get_state(db, "paused").strip().lower() == "true",
        "regime": get_state(db, "regime") or "BULL",
        "buckets": buckets,
        "scorecard": scorecard,
        "positions": positions,
        "engine_balances": engine_balances,
        "wash_locks": wash_locks,
        "recent_ledger": recent_ledger,
        "price_warnings": price_warnings,
        "config": {
            "splits": cfg.get("splits", dict(DEFAULT_SPLITS)),
            "core_weights": cfg.get(
                "core_weights", {"VOO": Decimal("0.75"), "QQQ": Decimal("0.25")}
            ),
            "min_order": parse_decimal(cfg.get("min_order", Decimal("10.00"))),
            "tax_rate": tax_rate,
            "monthly_deposit": parse_decimal(
                cfg.get("monthly_deposit", Decimal("100.00"))
            ),
            "shield_ticker": str(cfg.get("shield_ticker", "SGOV")),
            "watchlist": list(cfg.get("watchlist", []) or []),
            "radar_etf": str(cfg.get("radar_etf", "") or ""),
            "income_ticker": str(cfg.get("income_ticker", "") or ""),
            "bear_core_dip": bool(cfg.get("bear_core_dip", False)),
            "core_rotation": bool(cfg.get("core_rotation", False)),
        },
    }


def set_paused(db: Session, paused: bool) -> bool:
    set_state(db, "paused", "true" if paused else "false")
    db.commit()
    return paused


def simulate_deposit(
    db: Session,
    amount: Decimal,
    voo_price: Decimal,
    ts: Optional[str] = None,
    ref_id: Optional[str] = None,
    splits: Optional[Mapping[str, Decimal]] = None,
) -> bool:
    timestamp = ts or datetime.now().isoformat(timespec="seconds")
    reference = ref_id or f"deposit_{datetime.now().isoformat()}"
    return record_deposit(
        db, amount, voo_price, timestamp, reference, splits=splits
    )
