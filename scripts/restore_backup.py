"""Put a backup in the place of the database.

    DATABASE_PATH=/data/rifty.db python scripts/restore_backup.py /data/backups/rifty-20270514-030000.db

It takes a .db file or the zip from the site admin's page. The backup is checked first, and what is there now
is saved to the backups folder before anything changes. On the server, run it in the service's own shell, so
that it works on the file on the volume. The site can stay up. Everybody then sees the old state, and the jobs
fetch what is missing.
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

from services import backups  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Put a backup in the place of the database.")
    parser.add_argument("backup", help="a .db file from the backups folder, or a downloaded zip")
    parser.add_argument("--yes", action="store_true", help="do not ask first")
    options = parser.parse_args()
    load_dotenv()
    live = os.environ.get("DATABASE_PATH")
    if not live:
        raise SystemExit("DATABASE_PATH is not set, so it is not clear which database to replace.")
    if not os.path.exists(options.backup):
        raise SystemExit(f"There is no file {options.backup}.")
    if not options.yes and input(f"Replace {live} with {options.backup}? Type yes: ").strip().lower() != "yes":
        raise SystemExit("Nothing was changed.")
    try:
        before = backups.restore(options.backup)
    except backups.BackupError as error:
        raise SystemExit(f"{error} The database is as it was.")
    if before:
        print(f"Done. What was there before is saved as {os.path.join(backups.folder(), before)}")
    else:
        print("Done. There was no readable database before. If there was a broken file, it is still there, "
              "with .broken in its name.")


if __name__ == "__main__":
    main()
