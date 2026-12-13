"""
Smoke tests for the micro-allocator package.
"""

import os
import sys
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")


def test_module_imports():
    """All top-level modules import cleanly."""
    from core.db import VaultDB
    from core.ledger import get_buckets, record_deposit
    from core.broker import AlpacaBroker, SimulationBroker, get_broker
    from engines.allocation import run_shield_and_core
    from engines.sec_radar import run_radar
    from ops.scorecard import build_scorecard
    from ops.notify import send_email
    from ops.config import load_config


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
