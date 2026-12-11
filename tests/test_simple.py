"""
Simple test suite for micro-allocator modules.
This is a minimal test that can run in CI/CD environments.
"""

import sys
import os

# Add project root to Python path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/..")

def test_module_imports():
    """Test that all core modules can be imported."""
    
    # Test core modules
    from core.db import VaultDB
    from core.ledger import get_buckets, record_deposit
    from core.broker import AlpacaBroker
    
    # Test engine modules
    from engines.allocation import run_shield_and_core
    from engines.sec_radar import run_radar
    
    # Test ops modules
    from ops.scorecard import build_scorecard
    from ops.notify import send_email
    
    # Test AI modules
    from ai.gate import ask_risk_gate, GateVerdict
    
    print("✓ All modules imported successfully")
    return True

def test_basic_functionality():
    """Test basic functionality."""
    
    # Test database initialization
    from core.db import VaultDB
    db = VaultDB(":memory:")
    
    # Test basic ledger operation
    from core.ledger import get_buckets
    buckets = get_buckets(db, {"VOO": 100.0})
    
    print("✓ Basic functionality works")
    return True

def main():
    """Run all tests."""
    try:
        print("Running micro-allocator tests...")
        test_module_imports()
        test_basic_functionality()
        print("✅ All tests passed!")
        return 0
    except Exception as e:
        print(f"❌ Test failed: {e}")
        import traceback
        traceback.print_exc()
        return 1

if __name__ == "__main__":
    sys.exit(main())