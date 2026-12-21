"""
Comprehensive tests for the micro-allocator core modules.

Runs under pytest and also directly via ``python tests/test_core.py``.
"""

import ast
import os
import sys
from datetime import date
from decimal import Decimal
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")

from core.db import VaultDB
from core.ledger import (
    get_buckets,
    record_deposit,
    can_buy,
    record_buy,
    record_sell,
    record_dividend,
    record_payout,
)


def test_ast_airgap():
    """core/ must not import ai, ollama, httpx, requests or edgar."""
    core_dir = os.path.join(os.path.dirname(__file__), "..", "core")
    forbidden = {"ai", "ollama", "httpx", "requests", "edgar"}

    for root, _dirs, files in os.walk(core_dir):
        for file in files:
            if not (file.endswith(".py") and not file.startswith("__")):
                continue
            file_path = os.path.join(root, file)
            with open(file_path, "r", encoding="utf-8") as handle:
                tree = ast.parse(handle.read())

            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        root_mod = alias.name.split(".")[0]
                        assert root_mod not in forbidden, (
                            f"Forbidden import '{alias.name}' in {file_path}"
                        )
                elif isinstance(node, ast.ImportFrom):
                    root_mod = (node.module or "").split(".")[0]
                    assert root_mod not in forbidden, (
                        f"Forbidden import '{node.module}' in {file_path}"
                    )


def test_deposit_splits_and_idempotency():
    """$100 splits 65/20/15/0 across engines, logs SHADOW_VOO, rejects duplicates."""
    db = VaultDB(":memory:")
    assert record_deposit(db, Decimal("100.00"), Decimal("50.00"), "2026-12-01T00:00:00", "ref1") is True

    assert db.get_engine_cash("core") == Decimal("65.00")
    assert db.get_engine_cash("radar") == Decimal("20.00")
    assert db.get_engine_cash("shield") == Decimal("15.00")
    assert db.get_engine_cash("income") == Decimal("0.00")
    assert Decimal(db.get_state("virtual_cap")) == Decimal("100.00")

    conn = db._get_connection()
    rows = conn.execute(
        "SELECT kind, engine, usd FROM ledger ORDER BY id"
    ).fetchall()
    assert len(rows) == 5
    assert {r[1] for r in rows if r[0] == "DEPOSIT"} == {
        "core",
        "radar",
        "shield",
        "income",
    }
    assert sum(Decimal(r[2]) for r in rows if r[0] == "DEPOSIT") == Decimal("100.00")
    assert any(r[0] == "SHADOW_VOO" for r in rows)

    assert record_deposit(db, Decimal("50.00"), Decimal("50.00"), "2026-12-01T00:00:00", "ref1") is False
    assert conn.execute("SELECT COUNT(*) FROM ledger").fetchone()[0] == 5


def test_deposit_income_split():
    """A 4-way split funds the income sleeve; the residual lands in core."""
    db = VaultDB(":memory:")
    splits = {
        "core": Decimal("0.60"),
        "radar": Decimal("0.15"),
        "shield": Decimal("0.10"),
        "income": Decimal("0.15"),
    }
    assert (
        record_deposit(
            db, Decimal("100.00"), Decimal("50.00"), "2026-12-01T00:00:00", "ref_split", splits=splits
        )
        is True
    )
    assert db.get_engine_cash("core") == Decimal("60.00")
    assert db.get_engine_cash("radar") == Decimal("15.00")
    assert db.get_engine_cash("shield") == Decimal("10.00")
    assert db.get_engine_cash("income") == Decimal("15.00")

    # A 3-way split summing to 1.0 is valid (income defaults to zero).
    assert (
        record_deposit(
            db,
            Decimal("100.00"),
            Decimal("50.00"),
            "2026-12-02T00:00:00",
            "ref_3way",
            splits={"core": Decimal("0.70"), "radar": Decimal("0.20"), "shield": Decimal("0.10")},
        )
        is True
    )
    assert db.get_engine_cash("income") == Decimal("15.00")

    # Splits that do not sum to 1.0 are rejected.
    try:
        record_deposit(
            db,
            Decimal("100.00"),
            Decimal("50.00"),
            "2026-12-03T00:00:00",
            "ref_bad",
            splits={"core": Decimal("0.70"), "radar": Decimal("0.20"), "shield": Decimal("0.10"), "income": Decimal("0.10")},
        )
        raise AssertionError("expected ValueError for a split summing to 1.1")
    except ValueError:
        pass


def test_odd_cent_deposit_conservation():
    """$33.33 splits to cent-level precision and conserves the total."""
    db = VaultDB(":memory:")
    assert record_deposit(db, Decimal("33.33"), Decimal("50.00"), "2026-12-01T00:00:00", "ref_odd") is True

    assert db.get_engine_cash("core") == Decimal("21.66")
    assert db.get_engine_cash("radar") == Decimal("6.67")
    assert db.get_engine_cash("shield") == Decimal("5.00")

    conn = db._get_connection()
    rows = conn.execute("SELECT usd FROM ledger WHERE kind = 'DEPOSIT'").fetchall()
    total = sum((Decimal(r[0]) for r in rows), Decimal("0.00"))
    assert total == Decimal("33.33")


def test_tax_escrow_and_loss_offset():
    """Gains lock 27% escrow; a subsequent loss releases excess escrow."""
    db = VaultDB(":memory:")
    record_deposit(db, Decimal("100.00"), Decimal("50.00"), "2026-12-01T00:00:00", "ref_deposit")

    conn = db._get_connection()
    conn.execute(
        "INSERT INTO ledger (ts, kind, ticker, engine, usd, shares, pnl, ref_id) VALUES (?,?,?,?,?,?,?,?)",
        ("2026-12-01T00:00:00", "SELL", "AAPL", "core", "0.00", "0.00", "25.00", "ref_gain"),
    )

    buckets = get_buckets(db, {"AAPL": Decimal("150.00")})
    assert buckets["tax_escrow"] == Decimal("6.75")
    assert buckets["safe_to_pocket"] == Decimal("18.25")

    conn.execute(
        "INSERT INTO ledger (ts, kind, ticker, engine, usd, shares, pnl, ref_id) VALUES (?,?,?,?,?,?,?,?)",
        ("2026-12-01T00:00:00", "SELL", "MSFT", "core", "0.00", "0.00", "-10.00", "ref_loss"),
    )

    buckets = get_buckets(db, {"AAPL": Decimal("150.00"), "MSFT": Decimal("100.00")})
    assert buckets["tax_escrow"] == Decimal("4.05")
    assert buckets["safe_to_pocket"] == Decimal("10.95")


def test_wash_sale_31_days():
    """A loss sale locks buying for 31 days; buying resumes on day 31."""
    db = VaultDB(":memory:")
    record_deposit(db, Decimal("100.00"), Decimal("50.00"), "2026-12-01T00:00:00", "ref_deposit")

    record_buy(db, "AAPL", "core", Decimal("50.00"), Decimal("1.00"), Decimal("50.00"), "2026-12-01T00:00:00", "ref_buy")
    record_sell(db, "AAPL", "core", Decimal("40.00"), Decimal("1.00"), Decimal("40.00"), "2026-12-01T00:00:00", "ref_sell_loss")

    conn = db._get_connection()
    lock = conn.execute("SELECT unlock_date FROM wash_locks WHERE ticker = 'AAPL'").fetchone()
    assert lock is not None
    assert lock[0] == "2027-01-01"

    allowed, reason = can_buy(db, "AAPL", "core", Decimal("10.00"), Decimal("1000.00"), date(2026, 12, 31))
    assert allowed is False
    assert "Wash-sale" in reason

    allowed, reason = can_buy(db, "AAPL", "core", Decimal("10.00"), Decimal("1000.00"), date(2027, 1, 1))
    assert allowed is True, reason


def test_dividend_and_payout_guard():
    """A $10 dividend locks $2.70 escrow; payouts cannot exceed safe-to-pocket."""
    db = VaultDB(":memory:")
    record_deposit(db, Decimal("100.00"), Decimal("50.00"), "2026-12-01T00:00:00", "ref_deposit")
    record_dividend(db, "AAPL", "core", Decimal("10.00"), "2026-12-01T00:00:00", "ref_dividend")

    buckets = get_buckets(db, {"AAPL": Decimal("150.00")})
    assert buckets["tax_escrow"] == Decimal("2.70")
    assert buckets["safe_to_pocket"] == Decimal("7.30")

    try:
        record_payout(db, Decimal("10.00"), "2026-12-01T00:00:00", "ref_payout_bad")
        raise AssertionError("Payout exceeding safe_to_pocket should raise")
    except ValueError:
        pass

    assert record_payout(db, Decimal("5.00"), "2026-12-01T00:00:00", "ref_payout_ok") is True


def test_paper_vs_live_db_isolation():
    """ALPACA_PAPER selects the paper or live ledger file."""
    with patch.dict(os.environ, {"ALPACA_PAPER": "true"}):
        db = VaultDB(None)
        assert "paper_ledger.db" in db.db_path
        db.close()

    with patch.dict(os.environ, {"ALPACA_PAPER": "false"}):
        db = VaultDB(None)
        assert "live_ledger.db" in db.db_path
        db.close()


def test_cost_basis_is_total_cost():
    """Weighted buys accumulate total cost basis (not per-share)."""
    db = VaultDB(":memory:")
    record_deposit(db, Decimal("200.00"), Decimal("50.00"), "2026-12-01T00:00:00", "ref_deposit")

    record_buy(db, "AAPL", "core", Decimal("50.00"), Decimal("1.00"), Decimal("50.00"), "2026-12-01T00:00:00", "ref_b1")
    record_buy(db, "AAPL", "core", Decimal("60.00"), Decimal("1.00"), Decimal("60.00"), "2026-12-01T00:00:00", "ref_b2")

    position = db.get_position("AAPL", "core")
    assert position is not None
    assert position["shares"] == Decimal("2.00")
    assert position["basis"] == Decimal("110.00")


def test_get_engine_cash():
    """Engine cash reflects the persisted split."""
    db = VaultDB(":memory:")
    record_deposit(db, Decimal("100.00"), Decimal("50.00"), "2026-12-01T00:00:00", "ref_deposit")
    assert db.get_engine_cash("core") == Decimal("65.00")


def test_invariants_hold():
    """Tax escrow and safe-to-pocket never go negative across mixed activity."""
    db = VaultDB(":memory:")

    for i in range(6):
        record_deposit(db, Decimal(f"{10 + i}.00"), Decimal("50.00"), "2026-12-01T00:00:00", f"dep_{i}")
        record_dividend(db, "AAPL", "core", Decimal("5.00"), "2026-12-01T00:00:00", f"div_{i}")
        try:
            record_payout(db, Decimal("2.00"), "2026-12-01T00:00:00", f"pay_{i}")
        except ValueError:
            pass

    buckets = get_buckets(db, {})
    assert buckets["tax_escrow"] >= Decimal("0.00")
    assert buckets["safe_to_pocket"] >= Decimal("0.00")
    assert Decimal(db.get_state("virtual_cap")) >= Decimal("0.00")


def test_db_initialization():
    """All tables are created and state is seeded."""
    db = VaultDB(":memory:")
    conn = db._get_connection()

    assert len(conn.execute("SELECT * FROM kv_state").fetchall()) >= 4
    for table in ("ledger", "positions", "wash_locks", "ref_registry"):
        assert conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone() is not None


def test_ast_quantize_rounding():
    """Every quantize( call in api/ core/ ops/ engines/ scanners/ runner.py
    must pass an explicit rounding= (the audit found five defaults to
    ROUND_HALF_EVEN; money must always be ROUND_HALF_UP)."""
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    files: list[str] = []
    for target in ("api", "core", "ops", "engines", "scanners"):
        base = os.path.join(root, target)
        for dirpath, _dirs, names in os.walk(base):
            if "__pycache__" in dirpath:
                continue
            files.extend(
                os.path.join(dirpath, name)
                for name in names
                if name.endswith(".py")
            )
    runner_path = os.path.join(root, "runner.py")
    if os.path.exists(runner_path):
        files.append(runner_path)

    checked = 0
    offenders: list[tuple[str, int]] = []
    for path in sorted(files):
        with open(path, encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "quantize"
            ):
                continue
            checked += 1
            keywords = {keyword.arg for keyword in node.keywords}
            if "rounding" not in keywords:
                offenders.append((os.path.relpath(path, root), node.lineno))
    assert not offenders, f"quantize( without rounding=: {offenders}"
    assert checked > 0, "no quantize( calls found — check the scan paths"


def test_scorecard_monthly_series_rounds_half_up():
    """ops/scorecard quantizes the principal floor with ROUND_HALF_UP.

    A $100.005 deposit through a 100%-core split stores ``100.005`` in
    the DEPOSIT-ledger total (the residual core amount), so the cumulative
    principal accumulates to that exact half-cent tie and the series'
    ``Principal_Floor`` must round UP to 100.01 (a default ROUND_HALF_EVEN
    quantize would report 100.00).
    """
    from ops.scorecard import build_scorecard

    db = VaultDB(":memory:")
    assert (
        record_deposit(
            db,
            Decimal("100.005"),
            Decimal("100.00"),
            "2026-12-17T00:00:00",
            "ref_half_up",
            splits={"core": Decimal("1.0")},
        )
        is True
    )

    card = build_scorecard(db, {"VOO": Decimal("100.00")})
    assert card["df"][0]["Principal_Floor"] == Decimal("100.01")
    # Sanity: the tie really is a tie — banker's rounding would give 100.00.
    assert Decimal("100.005").quantize(Decimal("0.01")) == Decimal("100.00")


if __name__ == "__main__":
    failures = 0
    for name, func in sorted(globals().items()):
        if name.startswith("test_") and callable(func):
            try:
                func()
                print(f"PASS {name}")
            except Exception as exc:  # noqa: BLE001
                failures += 1
                print(f"FAIL {name}: {exc!r}")
    sys.exit(1 if failures else 0)
