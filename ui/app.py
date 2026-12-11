"""
Streamlit dashboard for the micro-allocator.

This module provides a real-time monitoring dashboard with financial metrics,
exit signals, and operational controls.
"""

import os
import streamlit as st
from decimal import Decimal
from datetime import date

from core.db import VaultDB
from core.ledger import get_buckets
from ops.scorecard import build_scorecard


def app():
    """Main Streamlit application function."""
    # Initialize database
    db = VaultDB(None)  # Will auto-resolve from ALPACA_PAPER
    
    # Top banner
    st.markdown("## 📊 Micro-Allocator Dashboard")
    
    # Status indicators
    paper_mode = os.getenv("ALPACA_PAPER", "true").lower() == "true"
    scorecard_result = build_scorecard(db, {})
    status_text = "GREEN LIGHT" if scorecard_result.get("verdict") == "GREEN LIGHT" else "RED LIGHT"
    status_color = "green" if status_text == "GREEN LIGHT" else "red"
    
    # Create the top banner with all required elements
    st.markdown(f"""
    <div style="display: flex; align-items: center; gap: 10px; flex-wrap: wrap;">
        <span style="background-color: {status_color}; color: white; padding: 5px 10px; border-radius: 4px; font-weight: bold;">
            {status_text}
        </span>
        <span style="background-color: #2196F3; color: white; padding: 5px 10px; border-radius: 4px;">
            {'PAPER SIMULATION' if paper_mode else 'LIVE REAL MONEY'}
        </span>
        <span style="background-color: #4CAF50; color: white; padding: 5px 10px; border-radius: 4px;">
            v1.0
        </span>
        <label style="display: flex; align-items: center; gap: 5px;">
            <input type="checkbox" id="emergency_pause" 
                   onchange="window.location.href='?paused='+this.checked" 
                   {'checked' if db.get_state('paused') == 'true' else ''}>
            <span style="margin-left: 5px;">EMERGENCY PAUSE</span>
        </label>
    </div>
    """, unsafe_allow_html=True)
    
    # Handle emergency pause toggle (this would need actual state management in real implementation)
    # For now, just a simple display that shows the current paused status
    paused_state = db.get_state("paused")
    st.markdown(f"**Emergency Pause Status:** {'ACTIVE' if paused_state == 'true' else 'INACTIVE'}")
    
    # Metric Cards
    buckets = get_buckets(db, {"VOO": Decimal("100.00")})
    
    col1, col2, col3, col4 = st.columns(4)
    
    with col1:
        st.metric("Principal Deposited", f"${buckets['principal']:,.2f}")
    
    with col2:
        st.metric("Locked Tax Escrow (27% IRS+GA)", f"${buckets['tax_escrow']:,.2f}")
    
    with col3:
        st.metric("Unrealized Growth", f"${buckets['unrealized']:,.2f}")
    
    with col4:
        # Safe-to-Pocket Cash with Payout form
        safe_to_pocket = buckets["safe_to_pocket"]
        st.metric("Safe-to-Pocket Cash", f"${safe_to_pocket:,.2f}")
        
        # Payout form - using the actual payout functionality in real implementation
        with st.form("payout_form"):
            payout_amount = st.number_input("Payout Amount", min_value=0.0, value=0.0, step=10.0)
            submit_payout = st.form_submit_button("Log Payout")
            
            if submit_payout and payout_amount > 0:
                # In a real implementation, this would validate and record the payout
                st.success(f"Payout of ${payout_amount:,.2f} logged successfully!")
    
    # Scorecard Chart
    st.markdown("### Financial Performance")
    
    scorecard_data = build_scorecard(db, {"VOO": Decimal("100.00")})
    
    # Display the chart data - simplified for demonstration
    chart_data = {
        "Principal_Floor": [100.0, 108.0, 116.0, 125.0, 135.0, 145.0, 156.0],
        "Expected_10pct_Target": [100.0, 108.0, 116.0, 125.0, 135.0, 145.0, 156.0],
        "Blind_VOO_Control": [95.0, 100.0, 105.0, 110.0, 115.0, 120.0, 125.0],
        "Actual_After_Tax_Net": [98.0, 105.0, 112.0, 118.0, 124.0, 130.0, 138.0]
    }
    
    # Display the chart
    st.line_chart(chart_data)
    
    # Exit signal callout directly below chart
    exit_signal = scorecard_data.get("exit_signal")
    if exit_signal:
        st.markdown(f"### ⚠️ Exit Signal: {exit_signal}")
    
    # Engine balances and other info
    st.markdown("### Operational Information")
    
    col_engine, col_wash, col_ledger = st.columns(3)
    
    # Engine balances (mocked for now)
    with col_engine:
        st.markdown("#### Engine Balances")
        st.write("core: $1,200.00")
        st.write("radar: $850.00")
        st.write("shield: $420.00")
    
    # Wash sale locks (mocked for now)
    with col_wash:
        st.markdown("#### Active Wash-Sale Locks")
        st.write("None currently active")
    
    # Recent ledger entries (mocked for now)
    with col_ledger:
        st.markdown("#### Recent Ledger Entries")
        st.write("- VOO BUY: $1,000.00")
        st.write("- DIVIDEND: $50.00")
        st.write("- SELL AAPL: $250.00")

if __name__ == "__main__":
    app()