"""
Engine-built watchlist suggestions.

The scanner fetches real daily bars for a candidate universe, scores each
ticker deterministically on momentum (1d/3mo/6mo) with a downside-volatility
penalty, optionally enriches the summary with Ollama commentary through the
shared risk gate (fail-safe: a VETO keeps the deterministic ranking), and
persists the ranked proposal to ``kv_state.watchlist_suggestion``.

Frequency follows trading reality rather than a calendar: a scan runs at most
once per ``scan_interval_days`` (default 14), is suppressed while wash-sale
locks are active (fewer tradeable events), when trading is off/paused, or when
radar cash cannot afford a single minimum-order buy.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Callable, Dict, List, Optional

from core.db import VaultDB

PCT = Decimal("0.01")

# Default candidate universe: the user's current watchlist plus liquid large
# and mid caps the scanner may propose from.
DEFAULT_UNIVERSE: List[str] = [
    "SOFI", "RKLB", "ASTS", "TOST", "IOT", "CFLT",
    "NVDA", "MSFT", "GOOGL", "AMZN", "META", "AAPL",
    "AMD", "PLTR", "UBER", "SHOP", "MELI", "SE",
    "CRWD", "PANW", "NOW", "SNOW", "DDOG", "NET",
    "SPOT", "COIN",
]

SUGGESTION_KEY = "watchlist_suggestion"
SCAN_STATE_KEY = "watchlist_scan_state"
DEFAULT_SCAN_INTERVAL_DAYS = 14
DEFAULT_TOP_N = 6


def _dec(value: Any) -> Decimal:
    return Decimal(str(value))


def _quantize(value: Decimal) -> Decimal:
    return value.quantize(PCT, rounding=ROUND_HALF_UP)


def _read_json(raw: str) -> Dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _record_suppression(db: VaultDB, reason: str) -> None:
    """Persist why the last scan was skipped so the UI can explain it."""
    state = _read_json(db.get_state(SCAN_STATE_KEY))
    if state.get("suppressed_reason") != reason:
        state["suppressed_reason"] = reason
        db.set_state(SCAN_STATE_KEY, json.dumps(state))


# ---------------------------------------------------------------------------
# Deterministic scoring
# ---------------------------------------------------------------------------


def compute_metrics(closes: List[Decimal]) -> Optional[Dict[str, Decimal]]:
    """
    Return {mom_1d, mom_3m, mom_6m, vol_3m} from daily closes (oldest first).

    Returns None when the series is too short to be meaningful (<20 closes),
    so the scanner never fabricates metrics for thinly traded names.
    """
    if len(closes) < 20:
        return None
    last = closes[-1]
    if last <= Decimal("0.00"):
        return None

    def momentum(days: int) -> Optional[Decimal]:
        if len(closes) <= days:
            return None
        base = closes[-1 - days]
        if base <= Decimal("0.00"):
            return None
        return (last / base - Decimal("1.00")) * Decimal("100.00")

    mom_1d = momentum(1)
    mom_3m = momentum(63)
    mom_6m = momentum(126)
    if mom_1d is None or mom_3m is None or mom_6m is None:
        return None

    # 3-month daily-return volatility (stdev, in percent).
    window = closes[-64:] if len(closes) >= 64 else closes
    returns: List[Decimal] = []
    for previous, current in zip(window, window[1:]):
        if previous > Decimal("0.00"):
            returns.append((current / previous - Decimal("1.00")) * Decimal("100.00"))
    if len(returns) < 10:
        return None
    mean = sum(returns) / Decimal(len(returns))
    variance = sum((r - mean) ** 2 for r in returns) / Decimal(len(returns) - 1)
    vol_3m = variance.sqrt()
    return {
        "mom_1d": _quantize(mom_1d),
        "mom_3m": _quantize(mom_3m),
        "mom_6m": _quantize(mom_6m),
        "vol_3m": _quantize(vol_3m),
    }


def _minmax(values: List[Decimal]) -> List[Decimal]:
    """Map each value onto 0..1 across the candidate set (flat if identical)."""
    if not values:
        return []
    low = min(values)
    high = max(values)
    span = high - low
    if span <= Decimal("0.00"):
        return [Decimal("0.50") for _ in values]
    return [((value - low) / span).quantize(PCT, rounding=ROUND_HALF_UP) for value in values]


def score_candidates(
    metrics: Dict[str, Dict[str, Decimal]], top_n: int = DEFAULT_TOP_N
) -> List[Dict[str, Any]]:
    """
    Rank scored tickers. Score is a bounded 0..100 blend:
    50% six-month momentum, 30% three-month momentum, 20% one-day momentum,
    minus a 10-point-scaled volatility penalty. Ties break on ticker.
    """
    if not metrics:
        return []
    tickers = sorted(metrics)
    mom6 = _minmax([metrics[t]["mom_6m"] for t in tickers])
    mom3 = _minmax([metrics[t]["mom_3m"] for t in tickers])
    mom1 = _minmax([metrics[t]["mom_1d"] for t in tickers])
    vol = _minmax([metrics[t]["vol_3m"] for t in tickers])

    ranked: List[Dict[str, Any]] = []
    for index, ticker in enumerate(tickers):
        score = (
            mom6[index] * Decimal("50.00")
            + mom3[index] * Decimal("30.00")
            + mom1[index] * Decimal("20.00")
            - vol[index] * Decimal("10.00")
        ).quantize(PCT, rounding=ROUND_HALF_UP)
        score = max(Decimal("0.00"), min(score, Decimal("100.00")))
        ranked.append(
            {
                "ticker": ticker,
                "score": score,
                "mom_1d": metrics[ticker]["mom_1d"],
                "mom_3m": metrics[ticker]["mom_3m"],
                "mom_6m": metrics[ticker]["mom_6m"],
                "vol_3m": metrics[ticker]["vol_3m"],
            }
        )
    ranked.sort(key=lambda item: (-item["score"], item["ticker"]))
    return ranked[:top_n]


# ---------------------------------------------------------------------------
# Frequency gate
# ---------------------------------------------------------------------------


def scan_gate(
    db: VaultDB,
    today: date,
    scan_interval_days: int = DEFAULT_SCAN_INTERVAL_DAYS,
    min_order: Optional[Decimal] = None,
) -> tuple[bool, str]:
    """
    Return ``(should_scan, reason)``. Scanning is allowed when trading is on
    and unpaused, no wash-sale locks are active, radar cash can afford at
    least one minimum-order buy, and the last scan is older than the interval.
    """
    if str(db.get_state("trading_mode") or "paper").strip().lower() == "off":
        return False, "trading mode is off"
    if str(db.get_state("paused") or "false").strip().lower() == "true":
        return False, "system is paused"
    locks = db.get_wash_locks()
    if locks:
        return False, f"{len(locks)} wash-sale lock(s) active"
    if min_order is not None and db.get_engine_cash("radar") < min_order:
        return False, "radar cash below minimum order"

    state = _read_json(db.get_state(SCAN_STATE_KEY))
    last_scan = str(state.get("last_scan") or "")
    if last_scan:
        try:
            last = datetime.fromisoformat(last_scan).date()
        except ValueError:
            last = None
        if last is not None and (today - last).days < scan_interval_days:
            return False, f"last scan {last_scan[:10]} (< {scan_interval_days}d)"
    return True, "due"


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def _fetch_metrics(
    broker: Any, universe: List[str]
) -> Dict[str, Dict[str, Decimal]]:
    metrics: Dict[str, Dict[str, Decimal]] = {}
    for ticker in universe:
        try:
            bars = broker.daily_bars(ticker, limit=140)
        except Exception as exc:
            print(f"Watchlist scanner: no bars for {ticker}: {exc}")
            continue
        closes = [_dec(bar.close) for bar in bars]
        computed = compute_metrics(closes)
        if computed is None:
            continue
        metrics[ticker] = computed
    return metrics


def run_watchlist_scan(
    db: VaultDB,
    broker: Any,
    gate_fn: Callable[[str, str], Any],
    cfg: Dict[str, Any],
    today: Optional[date] = None,
) -> Optional[Dict[str, Any]]:
    """
    Scan the candidate universe and persist a ranked watchlist suggestion.

    Returns the stored suggestion dict, or None when the gate suppressed the
    scan (a reason is printed). Any per-ticker failure degrades gracefully;
    an empty candidate set leaves the previous suggestion untouched.
    """
    today = today or date.today()
    interval = int(cfg.get("scan_interval_days", DEFAULT_SCAN_INTERVAL_DAYS))
    min_order = cfg.get("min_order")
    try:
        allowed, reason = scan_gate(
            db, today, interval, _dec(min_order) if min_order else None
        )
    except Exception:
        allowed, reason = True, "due"
    if not allowed:
        print(f"Watchlist scanner skipped: {reason}")
        _record_suppression(db, reason)
        return None

    universe = [str(t).upper() for t in (cfg.get("universe") or DEFAULT_UNIVERSE)]
    metrics = _fetch_metrics(broker, universe)
    if not metrics:
        print("Watchlist scanner: no candidates with enough price history")
        return None

    top_n = int(cfg.get("suggest_top_n", DEFAULT_TOP_N))
    ranked = score_candidates(metrics, top_n=top_n)

    summary_lines = [
        f"{item['ticker']}: score {item['score']} "
        f"(6mo {item['mom_6m']}%, 3mo {item['mom_3m']}%, 1d {item['mom_1d']}%, "
        f"vol {item['vol_3m']}%)"
        for item in ranked
    ]
    summary = "Watchlist candidates ranked by momentum and volatility:\n" + "\n".join(
        summary_lines
    )

    # Ollama commentary through the shared gate: a VETO or failure keeps the
    # deterministic ranking (notes only), never blocks the suggestion.
    notes = ""
    try:
        verdict = gate_fn("WATCHLIST_SUGGEST", summary)
        decision = getattr(verdict, "decision", None)
        reason_text = getattr(verdict, "reason", "") or ""
        if decision == "APPROVE":
            notes = str(reason_text)
        else:
            notes = f"AI gate: {decision or 'VETO'} — deterministic ranking kept."
    except Exception as exc:
        notes = f"AI gate unavailable ({exc}); deterministic ranking kept."

    suggestion = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "tickers": [item["ticker"] for item in ranked],
        "scores": [
            {
                "ticker": item["ticker"],
                "score": str(item["score"]),
                "mom_1d": str(item["mom_1d"]),
                "mom_3m": str(item["mom_3m"]),
                "mom_6m": str(item["mom_6m"]),
                "vol_3m": str(item["vol_3m"]),
            }
            for item in ranked
        ],
        "notes": notes,
        "universe_size": len(metrics),
    }
    db.set_state(SUGGESTION_KEY, json.dumps(suggestion))

    scan_state = _read_json(db.get_state(SCAN_STATE_KEY))
    scan_state["last_scan"] = datetime.now(timezone.utc).isoformat()
    scan_state.pop("suppressed_reason", None)
    db.set_state(SCAN_STATE_KEY, json.dumps(scan_state))
    print(
        "Watchlist scanner proposed: " + ", ".join(suggestion["tickers"])
    )
    return suggestion
