"""
notifications.py — In-app and email notifications.

All email sending is wrapped in try/except — a failed email never crashes the app.
Environment variables required for email:
  GMAIL_USER     — sender Gmail address
  GMAIL_PASSWORD — Gmail app password (not account password)
"""

import logging
import os
import smtplib
from datetime import datetime, timezone
from email.mime.text import MIMEText

import database as db

logger = logging.getLogger(__name__)

GMAIL_USER     = os.environ.get("GMAIL_USER", "")
GMAIL_PASSWORD = os.environ.get("GMAIL_PASSWORD", "")


def _now():
    return datetime.now(timezone.utc).isoformat()


def send_email(to_address, subject, body):
    """Send a plain-text email via Gmail SMTP. Silently logs on failure."""
    if not GMAIL_USER or not GMAIL_PASSWORD or not to_address:
        return
    try:
        msg = MIMEText(body, "plain")
        msg["Subject"] = subject
        msg["From"]    = GMAIL_USER
        msg["To"]      = to_address
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(GMAIL_USER, GMAIL_PASSWORD)
            server.sendmail(GMAIL_USER, to_address, msg.as_string())
    except Exception as exc:
        logger.warning("Email send failed to %s: %s", to_address, exc)


def create_notification(fantasy_team_id, message):
    """Store an in-app notification."""
    try:
        db.insert_notification(fantasy_team_id, message, _now())
    except Exception as exc:
        logger.warning("Failed to store notification: %s", exc)


def notify_team(fantasy_team_id, subject, message):
    """
    Store an in-app notification AND send an email if the team has an address set.
    Never raises.
    """
    create_notification(fantasy_team_id, message)
    try:
        team = db.get_fantasy_team(fantasy_team_id)
        if team and team["email"]:
            send_email(team["email"], subject, message)
    except Exception as exc:
        logger.warning("notify_team error for team %s: %s", fantasy_team_id, exc)
