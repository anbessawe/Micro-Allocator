#!/usr/bin/env python3
"""
Simple test runner for micro-allocator modules.
"""

import sys
import os

# Add project root to Python path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

def test_imports():
    """Test that all core modules can be imported successfully."""
    print("Testing module imports...")
    
    try:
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
        
        # Test UI module (this might fail if streamlit not installed)
        try:
            from ui.app import app
            print("✓ UI module imported successfully")
        except ImportError as e:
            print(f"⚠️  UI module import warning: {e}")
        
        # Test runner module
        from runner import main
        
        print("✓ All modules imported successfully")
        return True
        
    except Exception as e:
        print(f"✗ Import test failed: {e}")
        return False

def test_core_functionality():
    """Test basic functionality of core modules."""
    print("\nTesting core functionality...")
    
    try:
        from core.db import VaultDB
        from core.ledger import get_buckets
        
        # Test basic database functionality
        db = VaultDB(":memory:")
        print("✓ Database initialization works")
        
        # Test basic ledger functionality
        buckets = get_buckets(db, {"VOO": 100.0})
        print("✓ Ledger bucket calculation works")
        
        return True
        
    except Exception as e:
        print(f"✗ Core functionality test failed: {e}")
        return False

def main():
    """Run all tests."""
    print("Running micro-allocator test suite...")
    print("=" * 50)
    
    # Run import tests
    import_success = test_imports()
    
    # Run functionality tests  
    func_success = test_core_functionality()
    
    print("\n" + "=" * 50)
    if import_success and func_success:
        print("🎉 All tests PASSED!")
        return 0
    else:
        print("❌ Some tests FAILED")
        return 1

if __name__ == "__main__":
    sys.exit(main())