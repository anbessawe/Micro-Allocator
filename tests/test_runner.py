"""
Simple test runner for core module tests.
"""

import sys
import os

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tests.test_core import (
    test_ast_airgap,
    test_deposit_and_idempotency,
    test_odd_cent_deposit_conservation,
    test_tax_escrow_and_loss_offset,
    test_wash_sale_31_days,
    test_dividend_and_payout_guard,
    test_paper_vs_live_db_isolation,
    test_hypothesis_invariants,
    test_get_engine_cash,
    test_get_position,
    test_db_initialization
)

def main():
    """Run all tests and report results."""
    tests = [
        ("test_ast_airgap", test_ast_airgap),
        ("test_deposit_and_idempotency", test_deposit_and_idempotency),
        ("test_odd_cent_deposit_conservation", test_odd_cent_deposit_conservation),
        ("test_tax_escrow_and_loss_offset", test_tax_escrow_and_loss_offset),
        ("test_wash_sale_31_days", test_wash_sale_31_days),
        ("test_dividend_and_payout_guard", test_dividend_and_payout_guard),
        ("test_paper_vs_live_db_isolation", test_paper_vs_live_db_isolation),
        ("test_hypothesis_invariants", test_hypothesis_invariants),
        ("test_get_engine_cash", test_get_engine_cash),
        ("test_get_position", test_get_position),
        ("test_db_initialization", test_db_initialization)
    ]
    
    passed = 0
    failed = 0
    
    print("Running core module tests...")
    print("=" * 50)
    
    for test_name, test_func in tests:
        try:
            print(f"Running {test_name}...", end=" ")
            test_func()
            print("✓ PASSED")
            passed += 1
        except Exception as e:
            print("✗ FAILED")
            print(f"  Error: {e}")
            failed += 1
    
    print("=" * 50)
    print(f"Results: {passed} passed, {failed} failed")
    
    if failed == 0:
        print("🎉 All tests passed!")
        return 0
    else:
        print(f"❌ {failed} test(s) failed")
        return 1

if __name__ == "__main__":
    sys.exit(main())