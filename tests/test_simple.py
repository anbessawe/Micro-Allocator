"""
Smoke tests for the micro-allocator package.
"""

import os
import sys
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")


def test_module_imports():
    """All top-level modules import cleanly."""
    from core.db import VaultDB  # noqa: F401 — the import IS the assertion
    from core.ledger import get_buckets, record_deposit  # noqa: F401
    from core.broker import (  # noqa: F401
        AlpacaBroker,
        SimulationBroker,
        get_broker,
    )
    from engines.allocation import run_shield_and_core  # noqa: F401
    from engines.sec_radar import run_radar  # noqa: F401
    from ops.scorecard import build_scorecard  # noqa: F401
    from ops.notify import send_email  # noqa: F401
    from ops.config import load_config  # noqa: F401


def test_deposit_roundtrip():
    """A deposit updates engine cash and virtual_cap."""
    from core.db import VaultDB
    from core.ledger import record_deposit, get_buckets

    db = VaultDB(":memory:")
    assert record_deposit(db, Decimal("100.00"), Decimal("100.00"), "2026-12-01", "r1")
    assert db.get_engine_cash("core") == Decimal("65.00")
    buckets = get_buckets(db, {"VOO": Decimal("100.00")})
    assert buckets["principal"] == Decimal("100.00")


if __name__ == "__main__":
    test_module_imports()
    test_deposit_roundtrip()
    print("all smoke tests passed")
