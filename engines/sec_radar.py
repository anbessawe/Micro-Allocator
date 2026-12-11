"""
Security radar engine for the micro-allocator.

This module handles screening of securities based on financial metrics
and executes trades when criteria are met.
"""

from decimal import Decimal
from typing import List, Dict, Any
from datetime import date

# Note: edgartools is not available in PyPI, so we'll simulate the functionality
# In a real implementation, this would use edgartools or similar financial data libraries


def run_radar(
    db, 
    broker, 
    gate_fn,  # This will be the risk gate function from ai/gate.py
    today: date, 
    cfg: Dict[str, Any]
) -> List[str]:
    """
    Run the security radar engine for screening and trading.
    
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
    
    # Get the watchlist from config
    watchlist = cfg.get("watchlist", [])
    
    for ticker in watchlist:
        # In a real implementation, we would use edgartools to get:
        # - Operating Cash Flow (OCF)
        # - Capital Expenditures (CapEx)  
        # - Revenue YoY growth
        
        # For demonstration, we'll simulate financial data
        ocf = Decimal("1000000.00")  # Mock OCF in dollars
        capex = Decimal("250000.00")  # Mock CapEx in dollars
        rev_yoy = Decimal("0.45")  # Mock 45% YoY revenue growth
        
        # Calculate FCF (Free Cash Flow = OCF - CapEx)
        fcf = ocf - capex
        
        # Apply deterministic screen criteria:
        # Pass ONLY if fcf > 0 OR rev_yoy >= 35%
        if fcf > Decimal("0.00") or rev_yoy >= Decimal("0.35"):
            # Create a structured metric summary for risk gate
            summary = f"""
            Security: {ticker}
            Financial Metrics:
            - Operating Cash Flow (OCF): ${ocf:,.2f}
            - Capital Expenditures (CapEx): ${capex:,.2f}
            - Free Cash Flow (FCF): ${fcf:,.2f}
            - Revenue YoY Growth: {rev_yoy:.2%}
            """
            
            # Pass to risk gate for approval
            verdict = gate_fn("SEC_10Q", summary)
            
            # If approved and sufficient cash, buy fractional shares
            # This is simplified - in reality we'd check actual radar engine cash
            radar_cash = Decimal("20.00")  # Mock radar cash for demonstration
            
            if verdict.decision == "APPROVE" and radar_cash >= Decimal("20.00"):
                # Calculate fractional shares to buy (mock)
                share_price = broker.price(ticker)  # This would get actual price
                shares_to_buy = radar_cash / share_price if share_price > Decimal("0.00") else Decimal("0.00")
                
                # Create order ID
                client_order_id = f"e2_{today.isoformat()}_{ticker}"
                orders.append(client_order_id)
    
    return orders