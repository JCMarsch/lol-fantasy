"""Fetch the art of every champion from Riot's Data Dragon into the art folder.

    python scripts/fetch_champions.py                all that are missing
    python scripts/fetch_champions.py Jhin Ezreal    only these, even if they are there

About 170 pictures and 40 MB. Run it again when Riot brings out a new champion.
If Pillow is installed (pip install pillow) it also makes a small copy of each for the lists, which makes
pages much lighter on a phone, and it works out the colours for the page of a player who plays a champion that
Rifty does not know yet. Rifty itself does not need Pillow.
"""

import argparse
import io
import os
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

import pictures  # noqa: E402
from scripts import champion_moods  # noqa: E402

try:
    from PIL import Image
except ImportError:
    Image = None

DATA_DRAGON = "https://ddragon.leagueoflegends.com"
SMALL_WIDTH = 760


def get(address):
    answer = requests.get(DATA_DRAGON + address, timeout=30, headers={"User-Agent": "fantasy-league-art/1.0"})
    answer.raise_for_status()
    return answer


def champion_names():
    """Every champion as Data Dragon writes it in file names: "Jhin", "MonkeyKing"."""
    newest = get("/api/versions.json").json()[0]
    return sorted(get(f"/cdn/{newest}/data/en_US/champion.json").json()["data"])


def save(path, content):
    """In one step, so that a page never gets half a picture."""
    with open(f"{path}.part", "wb") as file:
        file.write(content)
    os.replace(f"{path}.part", path)


def small_copy(content):
    picture = Image.open(io.BytesIO(content))
    picture.thumbnail((SMALL_WIDTH, SMALL_WIDTH))
    result = io.BytesIO()
    picture.save(result, "WEBP", quality=80)
    return result.getvalue()


def fetch(names, folder, again=False):
    """Returns how many were fetched, and the names of those that did not work."""
    os.makedirs(folder, exist_ok=True)
    fetched, failed = 0, []
    for name in names:
        path = os.path.join(folder, f"{name}.jpg")
        if os.path.exists(path) and not again:
            continue
        try:
            content = get(f"/cdn/img/champion/splash/{name}_0.jpg").content
        except requests.RequestException as error:
            print(f"{name}: {error}")
            failed.append(name)
            continue
        if Image:
            save(os.path.join(folder, f"{name}-small.webp"), small_copy(content))
        save(path, content)                              # last: if it is there, everything of this champion is there
        fetched += 1
        time.sleep(0.2)                                  # be gentle with their server
    return fetched, failed


def main():
    parser = argparse.ArgumentParser(description="Fetch champion art into the art folder.")
    parser.add_argument("names", nargs="*", help="for example Jhin or LeeSin. Nobody = all of them")
    names = parser.parse_args().names
    load_dotenv()
    if not pictures.art_folder():
        raise SystemExit("There is no art folder. Set ART_FOLDER in .env first.")
    wanted = [pictures.champ_key(name) for name in names] or champion_names()
    fetched, failed = fetch(wanted, os.path.join(pictures.art_folder(), "champions"), again=bool(names))
    print(f"{fetched} fetched, {len(failed)} did not work.")
    if not Image:
        print("Pillow is not installed, so there are no small copies and no colours for new champions. Pages work, but load more.")
    else:
        new = champion_moods.add_new(pictures.art_folder())
        if new:
            print(f"New colours for {', '.join(new)}.")
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
