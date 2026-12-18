"""
Financial ledger calculations and transaction recording for the micro-allocator.

This module provides all financial ledger operations with strict decimal
handling and complete validation/error checking. All multi-row mutations run
inside an atomic transaction so idempotency and balances stay consistent.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List, Optional, Tuple

from core.db import VaultDB


CENT = Decimal("0.01")
TAX_RATE = Decimal("0.27")
WASH_SALE_DAYS = 31


def money(value: Decimal) -> Decimal:
    """Quantize a decimal to cents using ROUND_HALF_UP (banker-safe money math)."""
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _as_decimal(value: object) -> Decimal:
    """Coerce a value to Decimal without ever passing through float arithmetic."""
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _sum_ledger(db: VaultDB, kind: str, column: str) -> Decimal:
    """
    Sum a money column for a ledger kind in Python.

    SQLite's SUM() over TEXT columns coerces to REAL (float); we never rely on
    it for money. Columns here are internal constants, not user input.
    """
    assert column in {"usd", "pnl", "shares"}, "invalid ledger column"
    conn = db._get_connection()
    cursor = conn.execute(f"SELECT {column} FROM ledger WHERE kind = ?", (kind,))
    total = Decimal("0.00")
    for (value,) in cursor.fetchall():
        if value is None or value == "":
            continue
        total += _as_decimal(value)
    return total


ENGINES: Tuple[str, ...] = ("core", "radar", "shield", "income")


def _tax_buckets(db: VaultDB) -> Dict[str, Decimal]:
    """
    Compute the tax-related buckets that do not require market prices.

    Returns principal, net_taxable, tax_escrow and safe_to_pocket.
    """
    principal = _sum_ledger(db, "DEPOSIT", "usd")
    sell_pnl = _sum_ledger(db, "SELL", "pnl")
    dividend_usd = _sum_ledger(db, "DIVIDEND", "usd")
    payout_usd = _sum_ledger(db, "PAYOUT", "usd")

    net_taxable = sell_pnl + dividend_usd

    tax_escrow = max(Decimal("0.00"), money(net_taxable * TAX_RATE))

    safe_to_pocket = max(
        Decimal("0.00"), money(net_taxable - tax_escrow - payout_usd)
    )

    return {
        "principal": money(principal),
        "net_taxable": money(net_taxable),
        "tax_escrow": tax_escrow,
        "safe_to_pocket": safe_to_pocket,
    }


def get_buckets(db: VaultDB, prices: Dict[str, Decimal]) -> Dict[str, Decimal]:
    """
    Calculate financial buckets for tax and allocation purposes.

    Args:
        db: VaultDB instance for database access
        prices: Mapping of ticker to current price. Values may be Decimal or a
                decimal-string-compatible type; floats are coerced via str().

    Returns:
        Dictionary containing all financial buckets with Decimal values.
    """
    buckets = _tax_buckets(db)

    # Unrealized gains: sum(current_value - total_basis) across open positions.
    conn = db._get_connection()
    cursor = conn.execute("SELECT ticker, shares, basis FROM positions")

    unrealized = Decimal("0.00")
    for ticker, shares_raw, basis_raw in cursor.fetchall():
        shares = _as_decimal(shares_raw) if shares_raw else Decimal("0.00")
        basis = _as_decimal(basis_raw) if basis_raw else Decimal("0.00")

        if ticker in prices:
            current_price = _as_decimal(prices[ticker])
        elif shares != Decimal("0.00"):
            current_price = basis / shares
        else:
            current_price = Decimal("0.00")

        current_value = current_price * shares
        unrealized += current_value - basis

    buckets["unrealized"] = money(unrealized)
    return buckets


def record_deposit(
    db: VaultDB,
    amount: Decimal,
    voo_price: Decimal,
    ts: str,
    ref_id: str,
    splits: Optional[Dict[str, Decimal]] = None,
) -> bool:
    """
    Record a deposit and split it across the engines atomically.

    The full deposit is persisted using the engine ``splits`` mapping
    (default 65% core / 20% radar / 15% shield; an "income" key adds the
    fourth sleeve) with the rounding residual assigned to core so every
    engine receives its cash. A SHADOW_VOO row is written to track the
    "blind VOO" benchmark.

    Returns:
        True if recorded, False if the reference was already applied.

    Raises:
        ValueError: If amount or voo_price is not positive.
    """
    amount = _as_decimal(amount)
    voo_price = _as_decimal(voo_price)

    if amount <= Decimal("0.00"):
        raise ValueError("Deposit amount must be positive")
    if voo_price <= Decimal("0.00"):
        raise ValueError("VOO price must be positive")

    split_map = _effective_splits(splits)
    engine_amounts: List[Tuple[str, Decimal]] = []
    assigned = Decimal("0.00")
    for engine in ("radar", "shield", "income"):
        pct = split_map.get(engine, Decimal("0.00"))
        engine_amount = money(amount * pct)
        engine_amounts.append((engine, engine_amount))
        assigned += engine_amount
    core_amount = money(amount - assigned)
    engine_amounts.append(("core", core_amount))

    if db.has_ref(ref_id):
        return False

    try:
        with db.transaction() as conn:
            db.register_ref(conn, ref_id, ts)

            for engine, engine_amount in engine_amounts:
                conn.execute(
                    """
                    INSERT INTO ledger (ts, kind, ticker, engine, usd, shares, pnl, ref_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ts,
                        "DEPOSIT",
                        "",
                        engine,
                        str(engine_amount),
                        "0.00",
                        "0.00",
                        f"{ref_id}:{engine}",
                    ),
                )

            shadow_shares = core_amount / voo_price
            conn.execute(
                """
                INSERT INTO ledger (ts, kind, ticker, engine, usd, shares, pnl, ref_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts,
                    "SHADOW_VOO",
                    "VOO",
                    "core",
                    str(core_amount),
                    str(shadow_shares),
                    "0.00",
                    f"{ref_id}:shadow",
                ),
            )

            current_virtual_cap = _as_decimal(db.get_state("virtual_cap") or "0.00")
            db.set_state("virtual_cap", str(money(current_virtual_cap + amount)))
    except Exception as exc:
        # A concurrent writer may have registered the same reference first.
        if "UNIQUE" in str(exc).upper():
            return False
        raise

    return True


DEFAULT_SPLITS: Dict[str, Decimal] = {
    "core": Decimal("0.65"),
    "radar": Decimal("0.20"),
    "shield": Decimal("0.15"),
}


def _effective_splits(
    splits: Optional[Dict[str, Decimal]]
) -> Dict[str, Decimal]:
    """
    Validate and normalize an engine splits mapping.

    Unknown engines are rejected; weights must be non-negative and sum to
    1.0 (within a cent of tolerance). ``None`` falls back to the default
    65/20/15 split.
    """
    if splits is None:
        return dict(DEFAULT_SPLITS)
    cleaned: Dict[str, Decimal] = {}
    for raw_engine, raw_weight in splits.items():
        engine = str(raw_engine).strip().lower()
        if engine not in {"core", "radar", "shield", "income"}:
            raise ValueError(f"Unknown engine split: {raw_engine}")
        weight = _as_decimal(raw_weight)
        if weight < Decimal("0.00"):
            raise ValueError("Engine split weights must be non-negative")
        cleaned[engine] = weight
    total = sum(cleaned.values(), Decimal("0.00"))
    if abs(total - Decimal("1.00")) > Decimal("0.0001"):
        raise ValueError("Engine split weights must sum to 1.0")
    return cleaned


def can_buy(
    db: VaultDB,
    ticker: str,
    engine: str,
    usd: Decimal,
    settled_cash: Decimal,
    today: date,
) -> Tuple[bool, str]:
    """
    Check whether a buy transaction may execute.

    Enforces the system pause flag, the 31-day IRS wash-sale lockout and cash
    availability for both the engine and the settlement account.
    """
    usd = _as_decimal(usd)
    settled_cash = _as_decimal(settled_cash)

    if usd <= Decimal("0.00"):
        return False, "Buy amount must be positive"

    if db.get_state("paused").lower() == "true":
        return False, "System is currently paused"

    conn = db._get_connection()
    cursor = conn.execute(
        "SELECT unlock_date FROM wash_locks WHERE ticker = ?", (ticker,)
    )
    lock_result = cursor.fetchone()
    if lock_result is not None:
        try:
            unlock_date = date.fromisoformat(lock_result[0])
        except (TypeError, ValueError):
            unlock_date = None
        if unlock_date is not None and today < unlock_date:
            return (
                False,
                f"Wash-sale lockout for {ticker} active until {unlock_date.isoformat()}",
            )

    engine_cash = db.get_engine_cash(engine)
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
    db: VaultDB,
    ticker: str,
    engine: str,
    usd: Decimal,
    shares: Decimal,
    price: Decimal,
    ts: str,
    ref_id: str,
) -> bool:
    """
    Record a buy transaction and update the position's total cost basis.

    ``basis`` is stored as total cost (not per-share) and is increased by the
    USD amount spent. Returns False if the reference was already applied.
    """
    usd = _as_decimal(usd)
    shares = _as_decimal(shares)
    price = _as_decimal(price)

    if usd <= Decimal("0.00") or shares <= Decimal("0.00") or price <= Decimal("0.00"):
        raise ValueError("Buy amount, shares and price must be positive")

    if db.has_ref(ref_id):
        return False

    try:
        with db.transaction() as conn:
            db.register_ref(conn, ref_id, ts)

            conn.execute(
                """
                INSERT INTO ledger (ts, kind, ticker, engine, usd, shares, pnl, ref_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ts, "BUY", ticker, engine, str(usd), str(shares), "0.00", ref_id),
            )

            cursor = conn.execute(
                "SELECT shares, basis FROM positions WHERE ticker = ? AND engine = ?",
                (ticker, engine),
            )
            existing_position = cursor.fetchone()

            if existing_position is None:
                new_shares = shares
                new_basis = usd
            else:
                old_shares = (
                    _as_decimal(existing_position[0])
                    if existing_position[0]
                    else Decimal("0.00")
                )
                old_basis = (
                    _as_decimal(existing_position[1])
                    if existing_position[1]
                    else Decimal("0.00")
                )
                new_shares = old_shares + shares
                new_basis = old_basis + usd

            conn.execute(
                """
                INSERT OR REPLACE INTO positions (ticker, engine, shares, basis, stop_price)
                VALUES (?, ?, ?, ?, ?)
                """,
                (ticker, engine, str(new_shares), str(money(new_basis)), "0.00"),
            )
    except Exception as exc:
        if "UNIQUE" in str(exc).upper():
            return False
        raise

    return True


def record_sell(
    db: VaultDB,
    ticker: str,
    engine: str,
    usd: Decimal,
    shares: Decimal,
    price: Decimal,
    ts: str,
    ref_id: str,
) -> bool:
    """
    Record a sell transaction, realize PnL, and apply wash-sale lockout on loss.

    The wash-sale unlock date is derived from the sale timestamp ``ts`` (not
    wall-clock time) so behavior is deterministic and replayable. Returns False
    if the reference was already applied.

    Raises:
        ValueError: If there is no open position or inputs are invalid.
    """
    usd = _as_decimal(usd)
    shares = _as_decimal(shares)
    price = _as_decimal(price)

    if usd < Decimal("0.00") or shares <= Decimal("0.00") or price <= Decimal("0.00"):
        raise ValueError("Sell shares and price must be positive")

    if db.has_ref(ref_id):
        return False

    try:
        with db.transaction() as conn:
            cursor = conn.execute(
                "SELECT shares, basis FROM positions WHERE ticker = ? AND engine = ?",
                (ticker, engine),
            )
            position_result = cursor.fetchone()
            if position_result is None:
                raise ValueError(f"No existing position for {ticker} in engine {engine}")

            old_shares = (
                _as_decimal(position_result[0])
                if position_result[0]
                else Decimal("0.00")
            )
            old_basis = (
                _as_decimal(position_result[1])
                if position_result[1]
                else Decimal("0.00")
            )

            if old_shares <= Decimal("0.00"):
                raise ValueError(f"Position for {ticker} in {engine} has no shares")
            if shares > old_shares:
                raise ValueError(
                    f"Cannot sell {shares} shares of {ticker}; only {old_shares} held"
                )

            db.register_ref(conn, ref_id, ts)

            sold_ratio = shares / old_shares
            cost_basis = old_basis * sold_ratio
            pnl = money(usd - cost_basis)

            conn.execute(
                """
                INSERT INTO ledger (ts, kind, ticker, engine, usd, shares, pnl, ref_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ts, "SELL", ticker, engine, str(usd), str(shares), str(pnl), ref_id),
            )

            if pnl < Decimal("0.00"):
                sale_day = _parse_date(ts)
                unlock_date = sale_day + timedelta(days=WASH_SALE_DAYS)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO wash_locks (ticker, unlock_date)
                    VALUES (?, ?)
                    """,
                    (ticker, unlock_date.isoformat()),
                )

            remaining_shares = old_shares - shares
            if remaining_shares <= Decimal("0.00"):
                conn.execute(
                    "DELETE FROM positions WHERE ticker = ? AND engine = ?",
                    (ticker, engine),
                )
            else:
                remaining_basis = money(old_basis - cost_basis)
                conn.execute(
                    """
                    UPDATE positions SET shares = ?, basis = ?
                    WHERE ticker = ? AND engine = ?
                    """,
                    (str(remaining_shares), str(remaining_basis), ticker, engine),
                )
    except Exception as exc:
        if "UNIQUE" in str(exc).upper():
            return False
        raise

    return True


def record_dividend(
    db: VaultDB, ticker: str, engine: str, usd: Decimal, ts: str, ref_id: str
) -> bool:
    """Record a dividend cash inflow. Returns False if already applied."""
    usd = _as_decimal(usd)
    if usd <= Decimal("0.00"):
        raise ValueError("Dividend amount must be positive")

    if db.has_ref(ref_id):
        return False

    try:
        with db.transaction() as conn:
            db.register_ref(conn, ref_id, ts)
            conn.execute(
                """
                INSERT INTO ledger (ts, kind, ticker, engine, usd, shares, pnl, ref_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ts, "DIVIDEND", ticker, engine, str(usd), "0.00", "0.00", ref_id),
            )
    except Exception as exc:
        if "UNIQUE" in str(exc).upper():
            return False
        raise

    return True


def record_payout(db: VaultDB, amount: Decimal, ts: str, ref_id: str) -> bool:
    """
    Record a payout (capital withdrawal) from safe-to-pocket cash.

    Raises:
        ValueError: If amount is not positive or exceeds safe_to_pocket.
    """
    amount = _as_decimal(amount)
    if amount <= Decimal("0.00"):
        raise ValueError("Payout amount must be positive")

    if db.has_ref(ref_id):
        return False

    safe_to_pocket = _tax_buckets(db)["safe_to_pocket"]
    if amount > safe_to_pocket:
        raise ValueError(
            f"Payout amount ({amount}) exceeds safe_to_pocket ({safe_to_pocket})"
        )

    try:
        with db.transaction() as conn:
            db.register_ref(conn, ref_id, ts)
            conn.execute(
                """
                INSERT INTO ledger (ts, kind, ticker, engine, usd, shares, pnl, ref_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ts, "PAYOUT", "", "core", str(money(amount)), "0.00", "0.00", ref_id),
            )
    except Exception as exc:
        if "UNIQUE" in str(exc).upper():
            return False
        raise

    return True


def _parse_date(ts: str) -> date:
    """Parse an ISO timestamp or date string, returning a date."""
    try:
        return datetime.fromisoformat(ts).date()
    except ValueError:
        return date.fromisoformat(ts[:10])
