"""
Notification system for the micro-allocator.

This module provides email notification capabilities with proper error handling.
"""

import os
import smtplib
from email.mime.text import MIMEText
from typing import Dict, Any, List
from decimal import Decimal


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