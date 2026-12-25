"""Accounts: making one with an invite link, what a password has to be, and the link for a new password."""

import hashlib
import secrets
from datetime import datetime, timedelta
from zoneinfo import available_timezones

from werkzeug.security import generate_password_hash

from database import users
from helpers import utc_text
from services.leagues import LeagueError, clean_name

MIN_PASSWORD = 8
LONGEST_PASSWORD = 200                                   # a password of a million signs would keep the server busy
MAX_NAME = 40
RESET_HOURS = 48
MOST_WITHOUT_A_LEAGUE = 30                               # new accounts in a day that have joined no league

FIRST_GUESSES = {"password", "passwort", "password1", "password123", "12345678", "123456789", "1234567890", "11111111",
                 "00000000", "qwertyui", "qwertyuiop", "qwerty123", "iloveyou", "leagueoflegends", "fantasylol"}


class AccountError(Exception):
    """problems = {name of the field: sentence}"""

    def __init__(self, problems):
        super().__init__(" ".join(problems.values()))
        self.problems = problems


# ── Checks ───────────────────────────────────────────────────────────────────

def password_problem(password, again, username):
    """What is wrong with a new password, as a sentence, or None."""
    if len(password) < MIN_PASSWORD:
        return f"It needs at least {MIN_PASSWORD} characters."
    if len(password) > LONGEST_PASSWORD:
        return f"It can have at most {LONGEST_PASSWORD} characters."
    if password.lower() in FIRST_GUESSES or password.lower() == username.lower() or len(set(password)) < 3:
        return "That one is too easy to guess. Three words in a row are good and easy to remember."
    if password != again:
        return "The two passwords are not the same."
    return None


def check_names(username, display_name):
    """Returns both without spaces around them, or raises an AccountError."""
    problems, cleaned = {}, []
    for field, name, what in (("username", username, "The username"), ("display_name", display_name, "The name")):
        try:
            cleaned.append(clean_name(name, MAX_NAME, field, what))
        except LeagueError as error:
            problems.update(error.problems)
    if problems:
        raise AccountError(problems)
    return cleaned


# ── Making one ───────────────────────────────────────────────────────────────

def check_new(username, display_name, password, again):
    """Everything that can be checked without telling anything about others. Returns (username, name)."""
    problems = {}
    try:
        username, display_name = check_names(username, display_name)
    except AccountError as error:
        problems = error.problems
    problem = password_problem(password, again, username)
    if problem:
        problems["password"] = problem
    if problems:
        raise AccountError(problems)
    return username, display_name


def create(username, display_name, password, time_zone, now):
    """Returns the new account. The caller has made sure that the person has an invite link that works."""
    a_day_ago = utc_text(datetime.fromisoformat(now.replace("Z", "+00:00")) - timedelta(days=1))
    if users.without_a_league(a_day_ago) >= MOST_WITHOUT_A_LEAGUE:
        raise AccountError({"username": "Too many new accounts were made today. Try again tomorrow."})
    if time_zone not in available_timezones():
        time_zone = "Europe/London"
    user_id = users.create(username, generate_password_hash(password), display_name, now, time_zone=time_zone)
    if user_id is None:
        raise AccountError({"username": "That username is taken. Try another one."})
    return users.get(user_id)


# ── A link for a new password ────────────────────────────────────────────────
# The site admin makes it and sends it to somebody who has forgotten their password. It works once.

def make_reset_link(user_id, made_by, now):
    """Returns the token for the address. It can't be shown again: we keep only a hash of it."""
    token = secrets.token_urlsafe(32)
    expires_at = utc_text(datetime.fromisoformat(now.replace("Z", "+00:00")) + timedelta(hours=RESET_HOURS))
    users.save_reset_link(user_id, _hash(token), made_by, expires_at)
    return token


def person_of_reset_link(token, now):
    """The account, or None if the link has been used, is too old or was never ours."""
    return users.of_reset_link(_hash(token), now)


def use_reset_link(token, password, now):
    """Saves the new password and signs out every device. Returns the account, or None if the link is no good."""
    return users.use_reset_link(_hash(token), generate_password_hash(password), now)


def _hash(token):
    # A plain hash is enough here. A password needs a slow one because people choose it; this is random and long.
    return hashlib.sha256(token.encode()).hexdigest()
