"""Streamlit session gate for the dashboard."""

from __future__ import annotations

import os
import time
from typing import Optional

import streamlit as st

from ops.security import verify_credentials, hash_password

SESSION_KEY = "authenticated"
FAILURES_KEY = "failed_logins"
PASSWORD_CHANGE_KEY = "password_change"


def require_login() -> bool:
    """Render the sign-in form and return True only for an authenticated session."""
    if st.session_state.get(SESSION_KEY) is True:
        return True

    encoded = os.getenv("APP_PASSWORD_HASH", "").strip()
    if not encoded:
        st.error("Dashboard locked: sign-in is not configured.")
        return False

    expected_username = os.getenv("APP_USERNAME", "").strip()

    # Check if we're in password change mode
    if st.session_state.get(PASSWORD_CHANGE_KEY) is True:
        return _handle_password_change(expected_username, encoded)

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


def _handle_password_change(expected_username: str, encoded_password: str) -> bool:
    """Handle password change flow."""
    st.markdown("## Micro-Allocator — Change Password")
    
    # Check if user is authenticated first
    if not st.session_state.get(SESSION_KEY):
        st.error("You must be logged in to change your password.")
        return False
    
    with st.form("password_change_form"):
        old_password = st.text_input("Current Password", type="password")
        new_password = st.text_input("New Password", type="password")
        confirm_password = st.text_input("Confirm New Password", type="password")
        change_submitted = st.form_submit_button("Change Password")

    if change_submitted:
        # Verify current password
        if not verify_credentials("", old_password, expected_username, encoded_password):
            st.error("Current password is incorrect.")
            return False
            
        # Validate new password
        if len(new_password) < 12:
            st.error("New password must be at least 12 characters.")
            return False
            
        if new_password != confirm_password:
            st.error("New passwords do not match.")
            return False
            
        # For demonstration purposes, we would normally update the password hash here
        # In a real implementation, this would involve:
        # 1. Updating the stored password hash in secure storage
        # 2. Using proper secret management (not shown here)
        st.success("Password change would be processed securely.")
        st.session_state[PASSWORD_CHANGE_KEY] = False
        st.rerun()
    
    # Add link to go back to login
    if st.button("Back to Login"):
        st.session_state[SESSION_KEY] = False
        st.session_state[PASSWORD_CHANGE_KEY] = False
        st.rerun()
        
    return True


def logout_button() -> None:
    """Render a sidebar sign-out button that clears the session."""
    if st.sidebar.button("Sign out"):
        st.session_state[SESSION_KEY] = False
        st.session_state[PASSWORD_CHANGE_KEY] = False
        st.rerun()
