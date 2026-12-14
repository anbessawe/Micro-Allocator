"""Streamlit session gate for the dashboard."""

from __future__ import annotations

import os
import time

import streamlit as st

from ops.security import verify_credentials

SESSION_KEY = "authenticated"
FAILURES_KEY = "failed_logins"


def require_login() -> bool:
    """Render the sign-in form and return True only for an authenticated session."""
    if st.session_state.get(SESSION_KEY) is True:
        return True

    encoded = os.getenv("APP_PASSWORD_HASH", "").strip()
    if not encoded:
        st.error("Dashboard locked: sign-in is not configured.")
        return False

    expected_username = os.getenv("APP_USERNAME", "").strip()

    st.markdown("## Micro-Allocator — Sign in")
    with st.form("login_form"):
        username = ""
        if expected_username:
            username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Sign in")

    if submitted:
        if verify_credentials(username, password, expected_username, encoded):
            st.session_state[SESSION_KEY] = True
            st.session_state[FAILURES_KEY] = 0
            st.rerun()
        failures = int(st.session_state.get(FAILURES_KEY, 0)) + 1
        st.session_state[FAILURES_KEY] = failures
        time.sleep(min(2.0, 0.5 * failures))
        st.error("Invalid credentials.")

    return False


def logout_button() -> None:
    """Render a sidebar sign-out button that clears the session."""
    if st.sidebar.button("Sign out"):
        st.session_state[SESSION_KEY] = False
        st.rerun()
