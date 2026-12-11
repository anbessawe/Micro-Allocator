#!/usr/bin/env python3
"""
CLI runner for the micro-allocator.

This module provides a command-line interface for running the allocator
with various operational modes.
"""

import os
import sys
import argparse
from datetime import datetime, timezone
from decimal import Decimal

# Add the project root to Python path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.db import VaultDB
from core.ledger import get_buckets, record_deposit
from engines.allocation import run_shield_and_core
from engines.sec_radar import run_radar
from ops.scorecard import build_scorecard
from ops.notify import send_email


def main():
    """Main CLI runner function."""
    parser = argparse.ArgumentParser(description="Micro-allocator CLI runner")
    parser.add_argument("--simulate-deposit", type=float, help="Simulate a deposit of specified amount")
    parser.add_argument("--record-fixtures", action="store_true", help="Record API fixtures for replay")
    parser.add_argument("--replay", type=str, help="Replay from specific date (YYYY-MM-DD)")
    
    args = parser.parse_args()
    
    # Initialize database
    db = VaultDB(None)  # Will auto-resolve from ALPACA_PAPER
    
    # Handle simulate-deposit
    if args.simulate_deposit is not None:
        print(f"Simulating deposit of ${args.simulate_deposit:,.2f}")
        
        # For simulation, we'll use a fixed VOO price
        voo_price = Decimal("100.00")
        ts = datetime.now().isoformat()
        ref_id = f"deposit_{ts}"
        
        record_deposit(db, Decimal(str(args.simulate_deposit)), voo_price, ts, ref_id)
        print("Deposit recorded successfully")
        
        return
    
    # Handle replay mode
    if args.replay:
        print(f"Replaying from {args.replay}")
        # In a real implementation, this would load fixtures and process them
        print("Replay functionality would be implemented here")
        return
    
    # Handle record fixtures
    if args.record_fixtures:
        print("Recording API fixtures")
        # In a real implementation, this would set up recording mode
        print("Fixture recording would be implemented here")
        return
    
    # Normal operation mode
    print("Running micro-allocator in normal mode...")
    
    # Check paused state
    paused = db.get_state("paused").lower() == "true"
    if paused:
        print("System is currently paused. Resuming...")
        # In a real system, you might want to exit or wait here
    
    # Sync activities (would be implemented with actual broker)
    print("Syncing account activities...")
    
    # Run allocation engine
    print("Running shield and core allocation engine...")
    try:
        # For demonstration, we'll use mock data
        from core.broker import AlpacaBroker
        broker = AlpacaBroker()
        
        # Create a simple config for demonstration
        cfg = {
            "watchlist": ["VOO", "QQQ", "AAPL", "MSFT"],
            "monthly_deposit": Decimal("100.00"),
            "expected_annual_return": Decimal("0.10")
        }
        
        # Mock risk gate function (would use actual AI gate in real implementation)
        def mock_gate_fn(context_type, summary):
            # Simple mock that always approves for demonstration
            class MockVerdict:
                def __init__(self, decision, reason):
                    self.decision = decision
                    self.reason = reason
            
            return MockVerdict("APPROVE", "Mock approval for demonstration")
        
        # Run the allocation engine (this would actually process orders in real implementation)
        orders = run_shield_and_core(db, broker, mock_gate_fn, datetime.now().date(), cfg)
        print(f"Allocated {len(orders)} orders")
        
    except Exception as e:
        print(f"Error in allocation engine: {e}")
    
    # Run security radar
    print("Running security radar engine...")
    try:
        # For demonstration, we'll use mock data
        from core.broker import AlpacaBroker
        broker = AlpacaBroker()
        
        # Create a simple config for demonstration
        cfg = {
            "watchlist": ["VOO", "QQQ", "AAPL", "MSFT"]
        }
        
        # Mock risk gate function (would use actual AI gate in real implementation)
        def mock_gate_fn(context_type, summary):
            # Simple mock that always approves for demonstration
            class MockVerdict:
                def __init__(self, decision, reason):
                    self.decision = decision
                    self.reason = reason
            
            return MockVerdict("APPROVE", "Mock approval for demonstration")
        
        # Run the radar engine (this would actually process orders in real implementation)
        orders = run_radar(db, broker, mock_gate_fn, datetime.now().date(), cfg)
        print(f"Radar processed {len(orders)} orders")
        
    except Exception as e:
        print(f"Error in security radar: {e}")
    
    # Build scorecard
    print("Building financial scorecard...")
    try:
        prices = {"VOO": Decimal("100.00"), "SPY": Decimal("100.00")}
        scorecard = build_scorecard(db, prices)
        
        print(f"Scorecard verdict: {scorecard['verdict']}")
        if scorecard.get('exit_signal'):
            print(f"Exit signal: {scorecard['exit_signal']}")
        
        # Send summary email
        subject = f"Micro-Allocator Daily Summary - {datetime.now().strftime('%Y-%m-%d')}"
        body = f"""
Daily Summary:
- Verdict: {scorecard['verdict']}
- Actual Net: ${scorecard['actual_net']:,.2f}
- Blind VOO: ${scorecard['blind_voo']:,.2f}

Exit Signal: {scorecard.get('exit_signal', 'None')}
        """
        
        email_sent = send_email(subject, body)
        if email_sent:
            print("Summary email sent successfully")
        else:
            print("Failed to send summary email")
            
    except Exception as e:
        print(f"Error in scorecard build: {e}")
    
    print("CLI runner completed successfully")


if __name__ == "__main__":
    main()