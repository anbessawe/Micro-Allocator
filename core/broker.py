"""
Broker interfaces for the micro-allocator.

Provides:
  * AlpacaBroker - live/paper trading through the Alpaca API. It reads real
    prices, submits real orders and only records fills reported by Alpaca.
  * SimulationBroker - deterministic, offline paper simulator. It is ONLY
    selected in paper mode when no Alpaca credentials are configured and is
    never used for live trading.
"""

import os
import time
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Dict, Any, Optional, Tuple, List
from datetime import date, UTC

from core.db import VaultDB
from core.ledger import (
    can_buy,
    record_buy,
    record_deposit,
    record_dividend,
    record_payout,
    record_sell,
)

try:
    from alpaca.trading.client import TradingClient
    from alpaca.trading.requests import MarketOrderRequest
    from alpaca.trading.enums import OrderSide, TimeInForce
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame
    from alpaca.data.enums import DataFeed

    ALPACA_AVAILABLE = True
except ImportError:
    ALPACA_AVAILABLE = False

# Account activities (deposits/payouts/dividends) are exposed by different
# alpaca-py surfaces depending on the installed version: the trading SDK's
# GetAccountActivitiesRequest (older), the broker SDK's BrokerClient (newer),
# or nothing at all (0.45 dropped both). The raw HTTP fallback below covers
# the last case so sync never silently disappears.
GetAccountActivitiesRequest = None
BrokerClient = None
try:
    from alpaca.trading.requests import GetAccountActivitiesRequest
except ImportError:
    try:
        from alpaca.broker.client import BrokerClient
        from alpaca.broker.requests import (
            GetAccountActivitiesRequest as BrokerGetAccountActivitiesRequest,
        )

        GetAccountActivitiesRequest = BrokerGetAccountActivitiesRequest
    except ImportError:
        pass


CENT = Decimal("0.01")


def _dec(value: object, default: Optional[Decimal] = None) -> Decimal:
    """Convert an API value to Decimal, falling back to default when empty."""
    if value is None or value == "":
        if default is None:
            raise ValueError("Missing numeric value from broker")
        return default
    return Decimal(str(value))


class AlpacaBroker:
    """Broker backed by the Alpaca trading and market-data APIs."""

    def __init__(self, record_dir: Optional[Path] = None):
        if not ALPACA_AVAILABLE:
            raise RuntimeError(
                "alpaca-py is not installed; cannot create AlpacaBroker"
            )

        self.is_paper = os.getenv("ALPACA_PAPER", "true").lower() == "true"
        api_key = os.getenv("ALPACA_API_KEY")
        secret_key = os.getenv("ALPACA_SECRET_KEY")
        if not api_key or not secret_key:
            raise RuntimeError("ALPACA_API_KEY and ALPACA_SECRET_KEY must be set")

        self.trading_client = TradingClient(api_key, secret_key, paper=self.is_paper)
        self.historical_data_client = StockHistoricalDataClient(api_key, secret_key)
        # Account activities live on TradingClient in older alpaca-py versions
        # and on BrokerClient in newer ones; pick whichever the install has.
        self.broker_client = (
            BrokerClient(api_key, secret_key, sandbox=self.is_paper, api_version="v2")
            if BrokerClient is not None
            else None
        )
        self._api_key = api_key
        self._secret_key = secret_key
        self.record_dir = record_dir

    @property
    def _trading_base_url(self) -> str:
        return (
            "https://paper-api.alpaca.markets"
            if self.is_paper
            else "https://api.alpaca.markets"
        )

    def _sync_activities_sources(self) -> List[Any]:
        """SDK clients exposing get_account_activities, best source first."""
        sources: List[Any] = []
        for client in (self.trading_client, self.broker_client):
            if client is not None and hasattr(client, "get_account_activities"):
                sources.append(client)
        return sources

    def _sync_activities_http(self, today_iso: str) -> List[Any]:
        """
        Raw-HTTP fallback for alpaca-py versions without a working activities
        client (GET /v2/account/activities on the trading API). Uses urllib so
        ``core/`` keeps its no-third-party-HTTP air-gap.
        """
        import json
        import urllib.parse
        import urllib.request

        query = urllib.parse.urlencode({"activity_types": "CSD,CSW,DIV"})
        request = urllib.request.Request(
            f"{self._trading_base_url}/v2/account/activities?{query}",
            headers={
                "APCA-API-KEY-ID": self._api_key,
                "APCA-API-SECRET-KEY": self._secret_key,
            },
        )
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return payload if isinstance(payload, list) else []

    def sync_activities(self, db: VaultDB, today_iso: str) -> int:
        """
        Sync CSD (deposits), CSW (payouts) and DIV (dividends) from the Alpaca
        Account Activities API into the local ledger.

        Tries each SDK activities source in turn, then the raw-HTTP fallback,
        so a version where one surface rejects the credentials (e.g. the
        broker SDK rejecting paper trading keys) still syncs. Failures are
        swallowed with a warning so a broker hiccup never corrupts the local
        ledger.
        """
        activities: Optional[List[Any]] = None
        errors: List[str] = []
        if GetAccountActivitiesRequest is not None:
            for source in self._sync_activities_sources():
                try:
                    request = GetAccountActivitiesRequest(
                        activity_types=["CSD", "CSW", "DIV"], date=today_iso
                    )
                    activities = source.get_account_activities(request)
                    break
                except Exception as exc:
                    errors.append(f"{type(source).__name__}: {exc}")
        if activities is None:
            try:
                activities = self._sync_activities_http(today_iso)
            except Exception as exc:
                errors.append(f"http: {exc}")
        if activities is None:
            print(f"Warning: failed to fetch account activities: {'; '.join(errors)}")
            return 0

        recorded = 0
        for activity in activities or []:
            try:
                recorded += self._record_activity(db, activity)
            except Exception as exc:
                print(f"Warning: skipped activity {activity!r}: {exc}")
        return recorded

    def _record_activity(self, db: VaultDB, activity: object) -> int:
        activity_type = str(getattr(activity, "activity_type", "")).split(".")[-1]
        ref_id = str(getattr(activity, "id", ""))
        if not ref_id:
            return 0
        symbol = getattr(activity, "symbol", "") or ""
        net_amount = _dec(getattr(activity, "net_amount", None), Decimal("0.00"))
        ts = str(getattr(activity, "date", "") or "")
        engine = "core"

        if activity_type == "CSD":
            voo_price = self.price("VOO")
            return 1 if record_deposit(db, net_amount, voo_price, ts, ref_id) else 0
        if activity_type == "CSW":
            return 1 if record_payout(db, net_amount, ts, ref_id) else 0
        if activity_type == "DIV":
            return 1 if record_dividend(db, symbol, engine, net_amount, ts, ref_id) else 0
        return 0

    def settled_cash(self, db: VaultDB) -> Decimal:
        """Return withdrawable cash, capped by virtual_cap in paper mode.

        The broker balance is a ceiling, not the capital base: the engine may
        only invest what the ledger has actually received (virtual_cap), so
        stray broker cash (e.g. Alpaca's default $100k paper balance) never
        leaks into engine decisions. Live mode uses the raw balance.
        """
        account = self.trading_client.get_account()
        cash_withdrawable = _dec(
            getattr(account, "cash_withdrawable", None),
            _dec(getattr(account, "cash", None), Decimal("0.00")),
        )
        virtual_cap = _dec(db.get_state("virtual_cap") or "0.00")
        if self.is_paper:
            return min(cash_withdrawable, virtual_cap)
        return cash_withdrawable

    def _submit_or_reuse(self, db: VaultDB, order_request: Any, client_order_id: str) -> Any:
        """
        Submit an order, reusing the existing order when Alpaca rejects the
        client_order_id as a duplicate. A duplicate means an earlier run
        already submitted this logical order (e.g. while the market was
        closed), so the live order is returned unchanged.
        """
        try:
            return self.trading_client.submit_order(order_request)
        except Exception as exc:
            if "must be unique" not in str(exc).lower():
                raise
            existing = self.trading_client.get_order_by_client_id(client_order_id)
            status = str(getattr(existing, "status", "")).split(".")[-1]
            if status in ("CANCELED", "REJECTED", "EXPIRED"):
                # The earlier order died (e.g. manual cancel during a ledger
                # reset); resubmit under a suffixed id so the dead order is
                # never reused with a stale notional.
                from datetime import datetime

                suffix = datetime.now().strftime("%H%M%S")
                order_request.client_order_id = f"{client_order_id}-{suffix}"
                print(
                    f"Order {client_order_id} was {status.lower()}; "
                    f"resubmitting as {order_request.client_order_id}"
                )
                return self.trading_client.submit_order(order_request)
            print(f"Reusing existing order {client_order_id} (duplicate submit)")
            return existing

    def buy_notional(
        self,
        db: VaultDB,
        ticker: str,
        usd: Decimal,
        engine: str,
        client_order_id: str,
        today: date,
        stop_price: Optional[Decimal] = None,
        fill_timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Submit a fractional notional buy and record the actual reported fill.

        When the market is closed the order stays pending; pass a short
        ``fill_timeout`` (the runner does) and the order is left for
        ``reconcile_pending`` to record on a later run.

        Raises:
            ValueError: If the buy is not permitted or the order fails.
        """
        usd = _dec(usd)
        settled_cash = self.settled_cash(db)
        allowed, reason = can_buy(db, ticker, engine, usd, settled_cash, today)
        if not allowed:
            raise ValueError(f"Cannot buy {ticker}: {reason}")

        order_request = MarketOrderRequest(
            symbol=ticker,
            notional=float(usd),
            side=OrderSide.BUY,
            time_in_force=TimeInForce.DAY,
            client_order_id=client_order_id,
        )
        order = self._submit_or_reuse(db, order_request, client_order_id)
        timeout = 30.0 if fill_timeout is None else fill_timeout
        try:
            order = self._await_fill(order, timeout=timeout)
        except ValueError:
            if fill_timeout is None:
                raise
            # Market closed (or slow fill): leave the order pending and let
            # reconcile_pending record it once it fills.
            print(
                f"Order {client_order_id} pending (market closed or slow fill)"
            )
            self._remember_pending(db, client_order_id, order, ticker, engine, usd)
            return {
                "success": False,
                "pending": True,
                "order_id": str(order.id),
                "client_order_id": client_order_id,
            }

        filled_shares = _dec(order.filled_qty)
        filled_price = _dec(order.filled_avg_price)
        if filled_shares <= Decimal("0.00") or filled_price <= Decimal("0.00"):
            raise ValueError(f"Order {client_order_id} reported no fill")

        actual_usd = filled_price * filled_shares
        record_buy(
            db,
            ticker,
            engine,
            actual_usd,
            filled_shares,
            filled_price,
            today.isoformat(),
            client_order_id,
        )
        # If this client_order_id was left pending by an earlier run, drop it
        # so reconcile_pending never re-records the same fill.
        self._forget_pending(db, client_order_id)
        # A resubmitted replacement order carries a suffixed client id.
        if str(order.client_order_id) != client_order_id:
            self._forget_pending(db, str(order.client_order_id))

        return {
            "success": True,
            "filled_price": filled_price,
            "filled_shares": filled_shares,
            "order_id": client_order_id,
        }

    def _forget_pending(self, db: VaultDB, client_order_id: str) -> None:
        """Remove a client_order_id from the pending-order tracking state."""
        pending = self.get_state_json(db, "pending_orders")
        orders = pending.get("orders", {}) if isinstance(pending, dict) else {}
        if client_order_id in orders:
            del orders[client_order_id]
            self.set_state_json(db, "pending_orders", {"orders": orders})

    def _remember_pending(
        self,
        db: VaultDB,
        client_order_id: str,
        order: Any,
        ticker: str,
        engine: str,
        usd: Decimal = Decimal("0.00"),
    ) -> None:
        """Track a pending order so a later run can record its fill."""
        pending = self.get_state_json(db, "pending_orders")
        orders = pending.get("orders", {}) if isinstance(pending, dict) else {}
        orders[client_order_id] = {
            "order_id": str(order.id),
            "ticker": ticker,
            "engine": engine,
            "notional": str(usd),
        }
        self.set_state_json(db, "pending_orders", {"orders": orders})

    def pending_notional(self, db: VaultDB) -> Decimal:
        """Total submitted-notional of orders awaiting a fill at the broker."""
        raw = self.get_state_json(db, "pending_orders")
        pending = raw.get("orders", {}) if isinstance(raw, dict) else {}
        total = Decimal("0.00")
        for meta in pending.values():
            try:
                total += _dec(meta.get("notional"), Decimal("0.00"))
            except ValueError:
                continue
        return total

    def _forget_pending(self, db: VaultDB, client_order_id: str) -> None:
        """Remove a client_order_id from the pending-order tracking state."""
        pending = self.get_state_json(db, "pending_orders")
        orders = pending.get("orders", {}) if isinstance(pending, dict) else {}
        if client_order_id in orders:
            del orders[client_order_id]
            self.set_state_json(db, "pending_orders", {"orders": orders})

    def reconcile_pending(self, db: VaultDB, today: date) -> int:
        """
        Record fills for orders left pending by earlier runs (e.g. submitted
        while the market was closed). Each pending client order id is stored
        in kv_state; once Alpaca reports it FILLED the fill is recorded with
        the same idempotency key, so nothing is double-counted.

        Returns the number of pending orders recorded.
        """
        raw = self.get_state_json(db, "pending_orders")
        pending = raw.get("orders", {}) if isinstance(raw, dict) else {}
        if not pending:
            return 0

        recorded = 0
        remaining: dict[str, dict] = {}
        for client_order_id, meta in pending.items():
            try:
                order = self.trading_client.get_order_by_id(meta["order_id"])
            except Exception as exc:
                print(f"Warning: could not fetch pending order {client_order_id}: {exc}")
                remaining[client_order_id] = meta
                continue
            status = str(getattr(order, "status", "")).split(".")[-1]
            if status == "FILLED":
                filled_shares = _dec(order.filled_qty)
                filled_price = _dec(order.filled_avg_price)
                if filled_shares > Decimal("0.00") and filled_price > Decimal("0.00"):
                    record_buy(
                        db,
                        str(meta["ticker"]),
                        str(meta["engine"]),
                        filled_price * filled_shares,
                        filled_shares,
                        filled_price,
                        today.isoformat(),
                        client_order_id,
                    )
                    recorded += 1
            elif status in ("CANCELED", "REJECTED", "EXPIRED"):
                pass  # drop: the order will never fill
            else:
                remaining[client_order_id] = meta

        self.set_state_json(db, "pending_orders", {"orders": remaining})
        return recorded

    @staticmethod
    def get_state_json(db: VaultDB, key: str) -> Any:
        import json

        raw = db.get_state(key)
        if not raw:
            return {}
        try:
            return json.loads(raw)
        except ValueError:
            return {}

    @staticmethod
    def set_state_json(db: VaultDB, key: str, value: Any) -> None:
        import json

        db.set_state(key, json.dumps(value))

    def _await_fill(self, order: Any, timeout: float = 30.0) -> Any:
        """Poll an order until it reaches a terminal state or timeout."""
        deadline = time.monotonic() + timeout
        status = str(getattr(order, "status", "")).split(".")[-1]
        while status not in ("FILLED", "CANCELED", "REJECTED", "EXPIRED"):
            if time.monotonic() >= deadline:
                raise ValueError(f"Order {order.id} did not fill within {timeout}s")
            time.sleep(1.0)
            order = self.trading_client.get_order_by_id(order.id)
            status = str(getattr(order, "status", "")).split(".")[-1]
        if status != "FILLED":
            raise ValueError(f"Order {order.id} ended with status {status}")
        return order

    def sell_all(
        self,
        db: VaultDB,
        ticker: str,
        engine: str,
        client_order_id: str,
        today: date,
    ) -> Dict[str, Any]:
        """Sell the entire tracked position, then record the actual fill."""
        position = db.get_position(ticker, engine)
        if not position or position["shares"] <= Decimal("0.00"):
            raise ValueError(f"No position found for {ticker} in engine {engine}")

        order_request = MarketOrderRequest(
            symbol=ticker,
            qty=float(position["shares"]),
            side=OrderSide.SELL,
            time_in_force=TimeInForce.DAY,
            client_order_id=client_order_id,
        )
        order = self.trading_client.submit_order(order_request)
        order = self._await_fill(order)

        filled_shares = _dec(order.filled_qty)
        filled_price = _dec(order.filled_avg_price)
        if filled_shares <= Decimal("0.00") or filled_price <= Decimal("0.00"):
            raise ValueError(f"Sell order {client_order_id} reported no fill")

        proceeds = filled_price * filled_shares
        record_sell(
            db,
            ticker,
            engine,
            proceeds,
            filled_shares,
            filled_price,
            today.isoformat(),
            client_order_id,
        )

        return {
            "success": True,
            "filled_price": filled_price,
            "filled_shares": filled_shares,
            "order_id": client_order_id,
        }

    def price(self, ticker: str) -> Decimal:
        """Return the latest daily close for a ticker (Decimal)."""
        bars = self._daily_bars(ticker, limit=1)
        if not bars:
            raise ValueError(f"No price data available for {ticker}")
        return _dec(bars[-1].close)

    def sma_200(self, ticker: str = "SPY") -> Tuple[Decimal, Decimal]:
        """Return (current_price, sma_200) computed from real daily bars.

        Uses the IEX date-window fallback (``daily_bars``) because the free
        Alpaca plan collapses ``limit`` requests on the SIP feed to a single
        bar, which would otherwise make the SMA equal the current price and
        pin the regime signal to a fake knife-edge.
        """
        bars = self.daily_bars(ticker, limit=200)
        if not bars:
            raise ValueError(f"No price data available for {ticker}")
        closes = [_dec(bar.close) for bar in bars]
        sma = sum(closes) / Decimal(len(closes))
        return closes[-1], sma.quantize(CENT, rounding=ROUND_HALF_UP)

    def _daily_bars(self, ticker: str, limit: int) -> List[Any]:
        request = StockBarsRequest(
            symbol_or_symbols=ticker, timeframe=TimeFrame.Day, limit=limit
        )
        bars = self.historical_data_client.get_stock_bars(request)
        return self._extract_bars(bars, ticker)

    def daily_bars(self, ticker: str, limit: int = 140) -> List[Any]:
        """
        Public daily-bar history (oldest first), e.g. for the scanner.

        Free Alpaca plans ignore ``limit`` on the default (SIP) feed and only
        permit recent data, so when that collapses to a single bar this falls
        back to an explicit IEX date window covering ~``limit`` trading days.
        """
        bars: List[Any] = []
        try:
            bars = self._daily_bars(ticker, limit=limit)
        except Exception:
            bars = []
        if len(bars) >= max(2, limit // 2):
            return bars
        return self._daily_bars_iex_window(ticker, limit) or bars

    def _daily_bars_iex_window(self, ticker: str, limit: int) -> List[Any]:
        """Daily bars over an explicit date window on the IEX feed."""
        from datetime import datetime, timedelta

        end = datetime.now(UTC)
        # ~1.6 calendar days per trading day, plus margin for holidays.
        start = end - timedelta(days=int(limit * 1.6) + 14)
        request = StockBarsRequest(
            symbol_or_symbols=ticker,
            timeframe=TimeFrame.Day,
            start=start,
            end=end,
            feed=DataFeed.IEX,
        )
        try:
            return self._extract_bars(
                self.historical_data_client.get_stock_bars(request), ticker
            )
        except Exception as exc:
            print(f"Warning: IEX window bars failed for {ticker}: {exc}")
            return []

    @staticmethod
    def _extract_bars(bars: Any, ticker: str) -> List[Any]:
        data = getattr(bars, "data", {})
        if isinstance(data, dict):
            return list(data.get(ticker, []))
        return list(bars[ticker])


class SimulationBroker:
    """
    Deterministic offline paper simulator.

    Used only in paper mode when no Alpaca credentials are available. It never
    contacts the network and always records simulated fills at configured prices.
    """

    def __init__(self, prices: Optional[Dict[str, Decimal]] = None):
        self.is_paper = True
        self.prices = {
            ticker: _dec(value) for ticker, value in (prices or {}).items()
        }

    def _price(self, ticker: str) -> Decimal:
        return self.prices.get(ticker, Decimal("100.00"))

    def sync_activities(self, db: VaultDB, today_iso: str) -> int:
        return 0

    def settled_cash(self, db: VaultDB) -> Decimal:
        return min(
            _dec(db.get_state("virtual_cap") or "0.00"),
            _dec(db.get_state("virtual_cap") or "0.00"),
        )

    def buy_notional(
        self,
        db: VaultDB,
        ticker: str,
        usd: Decimal,
        engine: str,
        client_order_id: str,
        today: date,
        stop_price: Optional[Decimal] = None,
        fill_timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        usd = _dec(usd)
        price = self._price(ticker)
        if price <= Decimal("0.00"):
            raise ValueError(f"Invalid simulated price for {ticker}")

        settled_cash = self.settled_cash(db)
        allowed, reason = can_buy(db, ticker, engine, usd, settled_cash, today)
        if not allowed:
            raise ValueError(f"Cannot buy {ticker}: {reason}")

        shares = usd / price
        record_buy(
            db,
            ticker,
            engine,
            usd,
            shares,
            price,
            today.isoformat(),
            client_order_id,
        )
        return {
            "success": True,
            "filled_price": price,
            "filled_shares": shares,
            "order_id": client_order_id,
        }

    def sell_all(
        self,
        db: VaultDB,
        ticker: str,
        engine: str,
        client_order_id: str,
        today: date,
    ) -> Dict[str, Any]:
        position = db.get_position(ticker, engine)
        if not position or position["shares"] <= Decimal("0.00"):
            raise ValueError(f"No position found for {ticker} in engine {engine}")

        price = self._price(ticker)
        shares = position["shares"]
        proceeds = price * shares
        record_sell(
            db,
            ticker,
            engine,
            proceeds,
            shares,
            price,
            today.isoformat(),
            client_order_id,
        )
        return {
            "success": True,
            "filled_price": price,
            "filled_shares": shares,
            "order_id": client_order_id,
        }

    def price(self, ticker: str) -> Decimal:
        return self._price(ticker)

    def sma_200(self, ticker: str = "SPY") -> Tuple[Decimal, Decimal]:
        price = self._price(ticker)
        return price, (price * Decimal("0.95")).quantize(CENT, rounding=ROUND_HALF_UP)


def get_broker(cfg: Optional[Dict[str, Any]] = None) -> Any:
    """
    Select a broker for the current configuration.

    - Explicit cfg["trading_mode"] = "live" -> AlpacaBroker (live).
    - Alpaca credentials present -> AlpacaBroker (paper or live per env).
    - Paper/off mode without credentials -> SimulationBroker.
    - Live mode without credentials -> RuntimeError (never fake live trades).
    """
    cfg = cfg or {}
    mode = str(cfg.get("trading_mode", "")).strip().lower()
    if mode == "off":
        return SimulationBroker(prices=cfg.get("prices", {}))
    paper_mode = mode != "live" and os.getenv("ALPACA_PAPER", "true").lower() == "true"
    have_keys = bool(
        (os.getenv("ALPACA_API_KEY") and os.getenv("ALPACA_SECRET_KEY"))
        or (cfg.get("alpaca_api_key") and cfg.get("alpaca_secret_key"))
    )

    if ALPACA_AVAILABLE and have_keys:
        if not (os.getenv("ALPACA_API_KEY") and os.getenv("ALPACA_SECRET_KEY")):
            # Seed the environment from an explicit config so the Alpaca
            # constructor (which reads os.environ) can use API-supplied keys.
            os.environ.setdefault("ALPACA_API_KEY", str(cfg["alpaca_api_key"]))
            os.environ.setdefault("ALPACA_SECRET_KEY", str(cfg["alpaca_secret_key"]))
        broker = AlpacaBroker()
        if mode == "live" and broker.is_paper:
            # Force a live trading client even when ALPACA_PAPER is true.
            broker.trading_client = TradingClient(
                os.getenv("ALPACA_API_KEY"),
                os.getenv("ALPACA_SECRET_KEY"),
                paper=False,
            )
        return broker

    if paper_mode:
        return SimulationBroker(prices=cfg.get("prices", {}))

    raise RuntimeError(
        "Live trading requires alpaca-py installed and ALPACA_API_KEY/ALPACA_SECRET_KEY"
    )
