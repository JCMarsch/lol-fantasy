"""Messages to people.

    send([3, 5], league_id, "trade", "Sam offers you a trade.", "/l/2/trades/7")
    send_once(..., key="result:2:14")          the same, but nobody gets a message with that key twice

They are kept in the database and shown in the inbox. If the server has the settings for email, people can have
them by email too. A message that cannot be stored or sent is written to the server's log and nothing else happens:
it must never stop a move, a trade or a draft.
"""

import json
import logging
import os
import queue
import smtplib
import threading
from email.message import EmailMessage

import clock
from database import connection as db
from database import messages, users
from helpers import utc_text

log = logging.getLogger(__name__)

# What people can switch off, with the words on their account page.
KINDS = {
    "trade": ("Trades", "Offers, answers, and trades that go through or are stopped."),
    "move": ("Moves and claims", "Whether you got the player you asked for."),
    "draft": ("The draft", "When it is, when it starts, and your turn while you are away."),
    "week": ("Week results", "Who won, when a week is final."),
    "rules": ("Rule changes", "What changes in a league, and from when."),
}
# Everybody gets these, because there is something to do or to know: a corrected team, playoffs that need a decision,
# the end of a season. Their kinds are "roster", "playoffs" and "league".


# ── Sending ──────────────────────────────────────────────────────────────────

def send(user_ids, league_id, kind, text, url):
    """Send one message to each person. url = the page it leads to, such as /l/2/trades/7."""
    send_once(user_ids, league_id, kind, text, url, key=None)


def send_once(user_ids, league_id, kind, text, url, key):
    """Like send(), for jobs that run again and again. The key says what the message is about."""
    try:
        with db.transaction():                           # inside another one, only this part is undone if it fails
            for user_id in set(user_ids):
                _send_to(users.get(user_id), league_id, kind, text, url, key)
    except Exception:
        log.exception("A message about league %s was not stored", league_id)


def _send_to(person, league_id, kind, text, url, key):
    if person is None or kind in quiet_kinds(person):
        return
    is_new = messages.add(person["id"], league_id, kind, text, url, key, utc_text(clock.now_utc()))
    if is_new and person["wants_email"] and person["email"] and email_is_set_up():
        address = person["email"]
        db.after_commit(lambda: _post(address, text))


def quiet_kinds(person):
    """What this person has switched off, as a list of kinds."""
    return json.loads(person["quiet_kinds"])


def save_choices(user_id, wanted, email, wants_email):
    """wanted = the kinds that are switched on."""
    quiet = [kind for kind in KINDS if kind not in wanted]
    messages.save_choices(user_id, json.dumps(quiet), email or None, wants_email)


# ── Email ────────────────────────────────────────────────────────────────────
# Off, unless the server has both settings. A thread of its own sends them one after the other, so no page ever waits
# for the mail server. What is still waiting when the site stops is lost, but it is in the inbox.

_waiting = queue.Queue()
_start_lock = threading.Lock()
_thread = None

MAIL_SERVER = "smtp.gmail.com"
SECONDS = 20                                             # after that we give up on the mail server


def email_is_set_up():
    return bool(os.environ.get("GMAIL_USER") and os.environ.get("GMAIL_PASSWORD"))


def _post(address, text):
    """Put an email in the queue. The first one starts the thread."""
    global _thread
    _waiting.put((address, text))
    with _start_lock:
        if _thread is None:
            _thread = threading.Thread(target=_send_what_waits, name="post", daemon=True)
            _thread.start()


def _send_what_waits():
    while True:
        address, text = _waiting.get()
        try:
            _send_email(address, text)
        except Exception as error:                       # without the address: the log is not the place for it
            log.warning("An email could not be sent: %s", type(error).__name__)


def _send_email(address, text):
    email = EmailMessage()
    email["Subject"] = "Rifty: " + (text if len(text) <= 60 else text[:57] + "...")
    email["From"] = os.environ["GMAIL_USER"]
    email["To"] = address
    email.set_content(f"{text}\n\nOpen your inbox in Rifty to see more. There you can also switch these emails off.\n")
    with smtplib.SMTP_SSL(MAIL_SERVER, 465, timeout=SECONDS) as server:
        server.login(os.environ["GMAIL_USER"], os.environ["GMAIL_PASSWORD"])
        server.send_message(email)
