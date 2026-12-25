"""Make the first site admin, or let yourself back in.

    DATABASE_PATH=rifty.db python scripts/create_admin.py alex

It asks for a password. If the account exists already, it gets the new password and becomes site admin,
and every device that was signed in to it is signed out. On the server, run it in the service's own shell,
so that it works on the file on the volume.
"""

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

import clock  # noqa: E402
import helpers  # noqa: E402
from database import connection as db  # noqa: E402
from database import users  # noqa: E402

MIN_PASSWORD = 8


def make_admin(username, password):
    """Returns the sentence to print."""
    with db.transaction():                   # the account and its rights, or neither
        password_hash = generate_password_hash(password)
        user = users.by_name(username)
        if user:
            users.set_password(user["id"], password_hash)
            users.make_site_admin(user["id"])
            return f"{user['username']} is site admin and has the new password."
        users.create(username, password_hash, username, helpers.utc_text(clock.now_utc()), is_site_admin=True)
        return f"Account {username} made. It is site admin."


def ask_password():
    password = getpass.getpass("New password: ")
    if len(password) < MIN_PASSWORD:
        raise SystemExit(f"The password needs at least {MIN_PASSWORD} characters. Nothing was changed.")
    if getpass.getpass("Once more: ") != password:
        raise SystemExit("The two are not the same. Nothing was changed.")
    return password


def main():
    parser = argparse.ArgumentParser(description="Make a site admin, or give an account a new password.")
    parser.add_argument("username")
    username = parser.parse_args().username.strip()
    if not 1 <= len(username) <= 40:
        raise SystemExit("The username needs 1 to 40 characters.")
    load_dotenv()
    db.check_at_start()
    print(make_admin(username, ask_password()))


if __name__ == "__main__":
    main()
