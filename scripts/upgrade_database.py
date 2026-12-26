"""Bring the database up to the version that this code needs.

    DATABASE_PATH=/data/rifty.db python scripts/upgrade_database.py

The server does this by itself before it starts the website, see Procfile. The steps are in services/upgrades.py.
Nothing happens if the database is up to date. Otherwise it first makes a backup and checks it, in the folder
"backups" next to the database. Then either all steps happen or none. So it can be started again at any time.

It stops with a sentence, and the website is not started, if the database is not one that it knows.
"""

import argparse
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

from database.connection import SCHEMA_VERSION  # noqa: E402
from services import backups, upgrades  # noqa: E402


def upgrade(path):
    """Returns what there is to say. Raises SystemExit with a sentence if it cannot be done."""
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return f"There is no database at {path} yet, so there is nothing to upgrade."
    try:
        version = upgrades.version_of(path)
        if version == SCHEMA_VERSION:
            return f"The database is up to date (version {version})."
        if version not in upgrades.can_start_from():
            raise SystemExit(f"{path} has version {version}. This code needs version {SCHEMA_VERSION} and knows no way "
                             "there. Nothing was changed. Is DATABASE_PATH right, and is this the newest code?")
        backup = backups.make_one_of(version)["name"]
        new = upgrades.bring_up(path)
    except (sqlite3.Error, OSError, backups.BackupError, upgrades.UpgradeError) as error:
        raise SystemExit(f"The upgrade did not work, and the database is as it was. {error}")
    return (f"The database went from version {version} to {SCHEMA_VERSION}: {', '.join(new) or 'somebody else was quicker'}. "
            f"What was there before is saved as {os.path.join(backups.folder(), backup)}")


def main():
    argparse.ArgumentParser(description="Bring the database up to the version that this code needs.").parse_args()
    load_dotenv()
    path = os.environ.get("DATABASE_PATH")
    if not path:
        raise SystemExit("DATABASE_PATH is not set, so it is not clear which database to upgrade.")
    print(upgrade(path))


if __name__ == "__main__":
    main()
