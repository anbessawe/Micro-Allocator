"""
Main financial tracker application entry point.
"""

import streamlit as st
from financial_tracker.ui import setup_financial_tracker_ui

def main():
    """Main entry point for the financial tracker application."""
    setup_financial_tracker_ui()

if __name__ == "__main__":
    main()