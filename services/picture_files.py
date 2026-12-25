"""Putting pictures into the art folder from a zip file.

The zip has the folders champions/, players/ and teams/ in it, or only some of them:

    players/chovy.webp       the player's name. Capital letters, spaces and signs make no difference.
    players/smash-dk.webp    with his pro team's short name if two players on the site have the same name
    teams/gen.png            the pro team's short name
    teams/gen-badge.png      its badge without the name, in dark colours. A player's card is pale, so it needs this one
    champions/Jhin.jpg       Riot's name for the champion, and Jhin-small.webp for a smaller copy

Nothing in a zip file is trusted. The name of a file inside it can be "../../app.py", it can say that it is a
picture and be something else, and a tiny zip can unpack to more than the disk holds. So we make up the name of
the saved file ourselves, look at the first bytes of every picture, and stop reading at a limit.
"""

import os
import re
import zipfile

from database import pro
from pictures import ART_FOLDERS, ENDINGS, champ_key, file_name_of

MAX_FILES = 1000
MAX_FILE = 3 * 1024 * 1024                 # one picture
MAX_TOTAL = 200 * 1024 * 1024              # all of them together, unpacked


class PictureError(Exception):
    """The whole zip was refused. str(error) says why."""


def import_zip(zip_path, art_folder):
    """Save the pictures of a zip file. Returns (saved, refused):
    ["players/chovy.webp", ...] and [("players/notes.txt", "It is not a picture."), ...]"""
    if not art_folder:
        raise PictureError("There is no art folder. Set ART_FOLDER first.")
    try:
        with zipfile.ZipFile(zip_path) as archive:
            return _import_all(archive, art_folder)
    except zipfile.BadZipFile:
        raise PictureError("This is not a zip file, or it is damaged.")


def _import_all(archive, art_folder):
    entries = [entry for entry in archive.infolist() if not entry.is_dir() and not _is_rubbish(entry.filename)]
    if len(entries) > MAX_FILES:
        raise PictureError(f"There are {len(entries)} files in it. {MAX_FILES} is the limit.")

    known = _known_names()
    saved, refused, room = [], [], MAX_TOTAL
    for entry in entries:
        kind, name, problem = _place_of(entry.filename, known)
        content = b"" if problem else _read(archive, entry)
        ending = _kind_of_picture(content)
        room -= len(content)
        if room < 0:
            raise PictureError(f"Unpacked, it is larger than {MAX_TOTAL // 1024 // 1024} MB. {len(saved)} pictures were saved.")
        if not problem and len(content) > MAX_FILE:
            problem = f"It is larger than {MAX_FILE // 1024 // 1024} MB."
        elif not problem and not ending:
            problem = "It is not a webp, png or jpg picture."
        if problem:
            refused.append((entry.filename, problem))
            continue
        _save(os.path.join(art_folder, kind), name, ending, content)
        saved.append(f"{kind}/{name}{ending}")
    return saved, refused


def _is_rubbish(path):
    """What a Mac adds to a zip without being asked."""
    return "__MACOSX" in path or path.replace("\\", "/").split("/")[-1].startswith(".")


def _place_of(path, known):
    """Where a file belongs: (folder, name without ending, what is wrong with it or None)"""
    parts = path.replace("\\", "/").split("/")
    kind = parts[-2] if len(parts) > 1 else ""
    if kind not in ART_FOLDERS:
        return "", "", "It has to be in a folder called players, teams or champions."
    name = os.path.splitext(parts[-1])[0]
    if kind == "champions":
        name = re.sub(r"[^A-Za-z-]", "", champ_key(name))
        return kind, name, None if name else "The name is not a champion's."
    # Only letters, figures and one hyphen are left, whatever was in the name before.
    player, hyphen, team = name.rpartition("-")
    name = f"{file_name_of(player)}-{file_name_of(team)}" if hyphen else file_name_of(name)
    return kind, name, known[kind].get(name, "Nobody in the database has this name." if kind == "players"
                                       else "No pro team has this short name.")


def _known_names():
    """{"players": {"chovy": None, "smash": "Two players ..."}, "teams": {"gen": None}}. None = nothing wrong."""
    players = {}
    for row in pro.names_and_teams():
        name, team = file_name_of(row["name"]), file_name_of(row["pro_team"] or "")
        if row["called_that"] > 1:
            players[name] = f"Several players are called {row['name']}. Name the file after their pro team too, for example {name}-{team or 'gen'}."
            players[f"{name}-{team}"] = None
        else:
            players[name] = None
    teams = {}
    for team in pro.teams():
        name = file_name_of(team["short_name"])
        teams[name] = teams[f"{name}-badge"] = None              # the logo, and the badge alone for the pale cards
    return {"players": players, "teams": teams}


def _read(archive, entry):
    """At most one byte more than allowed: the size that the zip itself gives can be a lie."""
    try:
        with archive.open(entry) as file:
            return file.read(MAX_FILE + 1)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError):
        return b""                         # damaged, with a password, or packed in a way we do not know


def _kind_of_picture(content):
    """".webp", ".png", ".jpg" or None, going by the first bytes and never by the name."""
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return ".webp"
    if content[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if content[:3] == b"\xff\xd8\xff":
        return ".jpg"
    return None


def _save(folder, name, ending, content):
    os.makedirs(folder, exist_ok=True)
    unfinished = os.path.join(folder, f"{name}.part")
    with open(unfinished, "wb") as file:
        file.write(content)
    os.replace(unfinished, os.path.join(folder, name + ending))     # in one step: nobody ever gets half a picture
    for other in ENDINGS:                                            # chovy.png makes way for the new chovy.webp
        if other != ending and os.path.exists(os.path.join(folder, name + other)):
            os.remove(os.path.join(folder, name + other))
