"""
Core allocation engine for the micro-allocator.

This module handles the allocation strategy between shield and core engines
based on market regime and tax optimization.
"""

import os
from decimal import Decimal
from typing import List, Dict, Any
from datetime import date

from core.db import VaultDB
from core.ledger import get_buckets
from core.broker import AlpacaBroker, ReplayBroker


def run_shield_and_core(
    db: VaultDB, 
    broker: AlpacaBroker | ReplayBroker,
    gate_fn,  # This will be the risk gate function from ai/gate.py
    today: date, 
    cfg: Dict[str, Any]
) -> List[str]:
    """
    Run the shield and core allocation engine.
    
    Args:
        db: VaultDB instance for database access
        broker: Broker instance (Alpaca or Replay)
        gate_fn: Function to call for risk gate evaluation
        today: Current date for timestamping
        cfg: Configuration dictionary with watchlist and other settings
        
    Returns:
        List of executed order IDs
    """
    orders = []
    
    # Determine market regime (BULL vs BEAR) based on SMA200
    spy_price, spy_sma200 = broker.sma_200("SPY")
    is_bull = spy_price >= spy_sma200
    
    # Update regime in database
    regime = "BULL" if is_bull else "BEAR"
    db.set_state("regime", regime)
    
    # Tax optimization: sweep tax escrow into SGOV if threshold met
    buckets = get_buckets(db, {"SGOV": Decimal("1.00")})  # Mock price for SGOV
    tax_sgov_basis = Decimal(db.get_state("tax_sgov_basis"))
    
    # Check if we can sweep tax escrow into SGOV (minimum $25.00)
    if buckets["tax_escrow"] - tax_sgov_basis >= Decimal("25.00"):
        # Sweep into SGOV (this would be a real order in production)
        client_order_id = f"tax_{today.isoformat()}"
        # In a real implementation, we would execute the order here
        orders.append(client_order_id)
        
        # Update tax_sgov_basis
        new_tax_sgov_basis = buckets["tax_escrow"]
        db.set_state("tax_sgov_basis", str(new_tax_sgov_basis))
    
    # Determine cash allocation based on market regime
    if is_bull:
        # In BULL market, allocate core cash to VOO/QQQ
        core_cash = broker.settled_cash(db)  # This would be the actual cash available
        
        # Call risk gate for MACRO_NEWS
        macro_summary = f"Market is in BULL regime with SPY at {spy_price} vs SMA200 at {spy_sma200}"
        verdict = gate_fn("MACRO_NEWS", macro_summary)
        
        if verdict.decision == "APPROVE":
            # Split core cash 75% VOO / 25% QQQ
            voo_amount = core_cash * Decimal("0.75")
            qqq_amount = core_cash * Decimal("0.25")
            
            # Execute VOO order (mock)
            voo_order_id = f"core_voo_{today.isoformat()}"
            orders.append(voo_order_id)
            
            # Execute QQQ order (mock)
            qqq_order_id = f"core_qqq_{today.isoformat()}"
            orders.append(qqq_order_id)
    
    else:
        # In BEAR market, route core cash to shield (SGOV)
        # This is simplified - in reality you'd check actual shield cash
        shield_cash = broker.settled_cash(db)  # Mock shield cash for demonstration
        
        if shield_cash >= Decimal("10.00"):
            client_order_id = f"shield_sgov_{today.isoformat()}"
            # In a real implementation, we would execute the order here
            orders.append(client_order_id)
    
    return orders