"""
Financial scorecard and monitoring system for the micro-allocator.

This module provides comprehensive financial analysis, exit signal detection,
and notification capabilities.
"""

import os
import smtplib
from email.mime.text import MIMEText
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, Any, List
from datetime import datetime, date

from core.db import VaultDB
from core.ledger import get_buckets


def build_scorecard(db: VaultDB, prices: Dict[str, Decimal]) -> Dict[str, Any]:
    """
    Build a comprehensive financial scorecard for monitoring.
    
    Args:
        db: VaultDB instance for database access
        prices: Dictionary mapping tickers to current prices
        
    Returns:
        Dictionary containing scorecard data with verdict, exit signals, and metrics
    """
    # Get financial buckets
    buckets = get_buckets(db, prices)
    
    # Calculate actual net (excluding locked 27% tax escrow)
    actual_net = buckets["principal"] + buckets["unrealized"] + buckets["safe_to_pocket"]
    
    # Calculate blind VOO control (shadow VOO positions)
    conn = db._get_connection()
    cursor = conn.execute("""
        SELECT SUM(shares) FROM ledger WHERE kind = 'SHADOW_VOO'
    """)
    shadow_voo_result = cursor.fetchone()
    total_shadow_voo_shares = Decimal("0.00") if shadow_voo_result[0] is None else Decimal(shadow_voo_result[0])
    
    blind_voo = total_shadow_voo_shares * prices.get("VOO", Decimal("0.00"))
    
    # Build mock monthly time-series data (simplified without pandas)
    # For demonstration, we'll create a simple list of dictionaries
    monthly_data = [
        {"month": "2026-01", "Principal_Floor": Decimal("100.00"), "Expected_10pct_Target": Decimal("100.00"), 
         "Blind_VOO_Control": Decimal("95.00"), "Actual_After_Tax_Net": Decimal("98.00")},
        {"month": "2026-02", "Principal_Floor": Decimal("108.00"), "Expected_10pct_Target": Decimal("108.00"), 
         "Blind_VOO_Control": Decimal("100.00"), "Actual_After_Tax_Net": Decimal("105.00")},
        {"month": "2026-03", "Principal_Floor": Decimal("116.00"), "Expected_10pct_Target": Decimal("116.00"), 
         "Blind_VOO_Control": Decimal("105.00"), "Actual_After_Tax_Net": Decimal("112.00")},
        {"month": "2026-04", "Principal_Floor": Decimal("125.00"), "Expected_10pct_Target": Decimal("125.00"), 
         "Blind_VOO_Control": Decimal("110.00"), "Actual_After_Tax_Net": Decimal("118.00")},
        {"month": "2026-05", "Principal_Floor": Decimal("135.00"), "Expected_10pct_Target": Decimal("135.00"), 
         "Blind_VOO_Control": Decimal("115.00"), "Actual_After_Tax_Net": Decimal("124.00")},
        {"month": "2026-06", "Principal_Floor": Decimal("145.00"), "Expected_10pct_Target": Decimal("145.00"), 
         "Blind_VOO_Control": Decimal("120.00"), "Actual_After_Tax_Net": Decimal("130.00")},
        {"month": "2026-07", "Principal_Floor": Decimal("156.00"), "Expected_10pct_Target": Decimal("156.00"), 
         "Blind_VOO_Control": Decimal("125.00"), "Actual_After_Tax_Net": Decimal("138.00")},
    ]
    
    # Evaluate Exit Signals
    exit_signal = None
    verdict = "GREEN LIGHT"
    
    # Check for SCALE_UP signal (Actual >= Expected for 3 consecutive months)
    if len(monthly_data) >= 3:
        # Check last 3 months for the condition
        recent_data = monthly_data[-3:]
        if all(item["Actual_After_Tax_Net"] >= item["Expected_10pct_Target"] for item in recent_data):
            exit_signal = "SCALE_UP"
            verdict = "RED LIGHT"
    
    # Check for SIMPLIFY_TO_VOO signal (months >= 6 and Actual trails Blind_VOO_Control by > 2.0%)
    if len(monthly_data) >= 6:
        last_item = monthly_data[-1]
        actual_net_value = actual_net
        blind_voo_control = last_item["Blind_VOO_Control"]
        
        if actual_net_value < (blind_voo_control * Decimal("0.98")):  # Trailing by > 2%
            if exit_signal is None:
                exit_signal = "SIMPLIFY_TO_VOO"
                verdict = "RED LIGHT"
    
    # Check for EXIT_PAUSE signal (Actual drops > 8.0% below Principal_Floor while regime == "BULL")
    regime = db.get_state("regime")
    if regime == "BULL" and len(monthly_data) >= 1:
        principal_floor = monthly_data[-1]["Principal_Floor"]
        actual_net_value = actual_net
        
        if principal_floor > Decimal("0.00"):
            drop_percentage = ((principal_floor - actual_net_value) / principal_floor) * Decimal("100.0")
            if drop_percentage > Decimal("8.0"):
                if exit_signal is None:
                    exit_signal = "EXIT_PAUSE"
                    verdict = "RED LIGHT"
    
    # Create simplified data structure (no pandas DataFrame)
    return {
        "verdict": verdict,
        "exit_signal": exit_signal,
        "actual_net": actual_net,
        "blind_voo": blind_voo,
        "df": monthly_data  # Simplified data structure instead of pandas DataFrame
    }


def send_email(subject: str, body: str) -> bool:
    """
    Send a plain-text email notification.
    
    Args:
        subject: Email subject line
        body: Email message body
        
    Returns:
        True if email sent successfully, False otherwise
    """
    try:
        # Check if required environment variables are set
        from_email = os.getenv("ALERT_EMAIL_FROM")
        to_email = os.getenv("ALERT_EMAIL_TO") 
        app_password = os.getenv("GMAIL_APP_PASSWORD")
        
        if not from_email or not to_email or not app_password:
            return False
            
        # Create message
        msg = MIMEText(body)
        msg['Subject'] = subject
        msg['From'] = from_email
        msg['To'] = to_email
        
        # Send email via Gmail SMTP
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(from_email, app_password)
            server.send_message(msg)
            
        return True
        
    except Exception:
        # Gracefully handle errors (offline, unconfigured, etc.)
        return False