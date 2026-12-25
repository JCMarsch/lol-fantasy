"""Put player photos and team logos into the art folder.

    python scripts/import_pictures.py pictures.zip

The zip has the folders players/ and teams/ in it. How the files have to be called is explained at the top of
services/picture_files.py. A picture that is there already is replaced. ART_FOLDER and DATABASE_PATH come from
.env or from the server's settings. On the server, run it in the service's own shell.

Photos should be cut out, with nothing behind the player, and show the head with some space for the shoulders.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

import pictures  # noqa: E402
from database import connection as db  # noqa: E402
from services import picture_files  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description="Put the pictures of a zip file into the art folder.")
    parser.add_argument("zip_file")
    zip_file = parser.parse_args().zip_file
    load_dotenv()
    db.check_at_start()
    try:
        saved, refused = picture_files.import_zip(zip_file, pictures.art_folder())
    except (picture_files.PictureError, FileNotFoundError) as error:
        raise SystemExit(str(error))
    for name, problem in refused:
        print(f"Left out {name!r}. {problem}")               # !r: a strange name cannot play tricks on the screen
    print(f"{len(saved)} pictures saved, {len(refused)} left out.")


if __name__ == "__main__":
    main()
