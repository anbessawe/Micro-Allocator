"""
Streamlit dashboard for the micro-allocator.

Displays live ledger metrics, real engine balances, active wash-sale locks,
recent ledger entries and an operational payout/pause control.
"""

import os
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import streamlit as st

# Use proper module imports instead of sys.path manipulation
from core.db import VaultDB
from core.broker import get_broker
from core.ledger import get_buckets, record_payout
from ops.config import load_config
from ops.scorecard import build_scorecard
from ui.auth import logout_button, require_login

# Get the project root path properly
PROJECT_ROOT = Path(__file__).resolve().parent.parent


CENT = Decimal("0.01")


def _on_pause_change() -> None:
    db = VaultDB(None)
    db.set_state("paused", "true" if st.session_state.get("emergency_pause") else "false")


def _held_tickers(db: VaultDB):
    conn = db._get_connection()
    rows = conn.execute("SELECT DISTINCT ticker FROM positions").fetchall()
    return [row[0] for row in rows if row[0]]


def _prices(cfg: dict, tickers) -> dict:
    prices = {}
    try:
        broker = get_broker(cfg)
    except RuntimeError:
        return prices
    for ticker in set(tickers):
        try:
            prices[ticker] = broker.price(ticker)
        except Exception:
            continue
    return prices


def app() -> None:
    """Main Streamlit application function."""
    st.set_page_config(page_title="Micro-Allocator", page_icon=":lock:", layout="wide")
    if not require_login():
        return
    logout_button()

    # Add financial tracker option in sidebar
    if st.session_state.get("authenticated"):
        col1, col2 = st.sidebar.columns(2)
        if col1.button("Main Dashboard"):
            st.session_state["financial_tracker"] = False
            st.rerun()
        if col2.button("Financial Tracker"):
            st.session_state["financial_tracker"] = True
            st.rerun()
        if st.sidebar.button("Change Password"):
            st.session_state["password_change"] = True
            st.rerun()

    # Check if user wants to see financial tracker instead of main dashboard
    if st.session_state.get("financial_tracker", False):
        try:
            # Import and run the financial tracker UI
            from financial_tracker.ui import setup_financial_tracker_ui
            setup_financial_tracker_ui()
        except ImportError:
            st.error("Financial tracker not available. Please ensure all modules are installed.")
        return

    db = VaultDB(None)
    cfg = load_config("config.yaml")
    paper_mode = os.getenv("ALPACA_PAPER", "true").lower() == "true"

    st.markdown("## Micro-Allocator Dashboard")

    prices = _prices(cfg, set(_held_tickers(db)) | {"VOO"})
    buckets = get_buckets(db, prices)
    scorecard = build_scorecard(
        db, prices, cfg.get("expected_annual_return", Decimal("0.10"))
    )

    is_green = scorecard.get("verdict") == "GREEN LIGHT"
    status_text = "GREEN LIGHT" if is_green else "RED LIGHT"
    status_color = "green" if is_green else "red"

    st.markdown(
        f"""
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
        </div>
        """,
        unsafe_allow_html=True,
    )

    paused = db.get_state("paused").lower() == "true"
    st.toggle(
        "EMERGENCY PAUSE",
        value=paused,
        key="emergency_pause",
        on_change=_on_pause_change,
    )

    col1, col2, col3, col4 = st.columns(4)
    with col1:
        st.metric("Principal Deposited", f"${buckets['principal']:,.2f}")
    with col2:
        st.metric("Locked Tax Escrow (27% IRS+GA)", f"${buckets['tax_escrow']:,.2f}")
    with col3:
        st.metric("Unrealized Growth", f"${buckets['unrealized']:,.2f}")
    with col4:
        safe_to_pocket = buckets["safe_to_pocket"]
        st.metric("Safe-to-Pocket Cash", f"${safe_to_pocket:,.2f}")

    with st.form("payout_form"):
        payout_amount = st.number_input(
            "Payout Amount", min_value=0.0, value=0.0, step=10.0
        )
        submit_payout = st.form_submit_button("Log Payout")
        if submit_payout and payout_amount > 0:
            amount = Decimal(str(payout_amount)).quantize(CENT, rounding=ROUND_HALF_UP)
            try:
                recorded = record_payout(
                    db, amount, date_today_iso(), f"payout_{date_today_iso()}_{amount}"
                )
                if recorded:
                    st.success(f"Payout of ${amount:,.2f} recorded")
                else:
                    st.info("This payout was already recorded")
            except ValueError as exc:
                st.error(str(exc))

    st.markdown("### Financial Performance")
    monthly_data = scorecard.get("df", [])
    if monthly_data:
        chart = {
            "Principal_Floor": [float(row["Principal_Floor"]) for row in monthly_data],
            "Expected_10pct_Target": [float(row["Expected_10pct_Target"]) for row in monthly_data],
            "Blind_VOO_Control": [float(row["Blind_VOO_Control"]) for row in monthly_data],
            "Actual_After_Tax_Net": [float(row["Actual_After_Tax_Net"]) for row in monthly_data],
        }
        st.line_chart(chart)
    else:
        st.info("No ledger history yet.")

    if scorecard.get("exit_signal"):
        st.markdown(f"### Exit Signal: {scorecard['exit_signal']}")

    st.markdown("### Operational Information")
    col_engine, col_wash, col_ledger = st.columns(3)

    with col_engine:
        st.markdown("#### Engine Balances")
        for engine in ("core", "radar", "shield"):
            st.write(f"{engine}: ${db.get_engine_cash(engine):,.2f}")

    with col_wash:
        st.markdown("#### Active Wash-Sale Locks")
        conn = db._get_connection()
        locks = conn.execute(
            "SELECT ticker, unlock_date FROM wash_locks ORDER BY unlock_date"
        ).fetchall()
        if locks:
            for ticker, unlock_date in locks:
                st.write(f"{ticker}: locked until {unlock_date}")
        else:
            st.write("None currently active")

    with col_ledger:
        st.markdown("#### Recent Ledger Entries")
        rows = conn.execute(
            "SELECT ts, kind, ticker, engine, usd FROM ledger ORDER BY id DESC LIMIT 10"
        ).fetchall()
        if rows:
            for ts, kind, ticker, engine, usd in rows:
                label = f"{kind} {ticker} ({engine})".strip()
                st.write(f"{ts[:10]} | {label}: ${Decimal(usd):,.2f}")
        else:
            st.write("No ledger entries yet")


def date_today_iso() -> str:
    from datetime import date

    return date.today().isoformat()


if __name__ == "__main__":
    app()
