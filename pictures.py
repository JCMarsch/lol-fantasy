"""Champion art, player photos and team logos.

None of them are in the repository. They lie in a folder on the server's disk, ART_FOLDER in the settings:

    champions/Jhin.jpg          named as Riot names them. scripts/fetch_champions.py gets them.
    champions/Jhin-small.webp   the same picture, smaller, for bands and lists. Not necessary.
    players/chovy.webp          cut out, with nothing behind him. scripts/import_pictures.py puts them there.
    teams/gen.webp              a pro team's logo, named after its short name, as it looks on a dark ground.
    teams/gen-badge.webp        its badge alone, dark enough for the pale card of a pro team. Not necessary.

A file that is missing never breaks a page: without a photo the champion stands alone, without a champion there
is a plain field of colour, and without a logo there is the team's short name. The site setting show_art = 0
switches everything off at once.

Player photos and team logos may only be seen behind the login. The functions here give nothing to somebody who
is not signed in, and blueprints/auth.py checks it again when the file itself is asked for.
"""

import json
import os
from collections import Counter
from datetime import timedelta

from flask import g, url_for
from markupsafe import Markup

import clock
from database import pro, site

ART_FOLDERS = ("champions", "players", "teams")
ENDINGS = (".webp", ".png", ".jpg")                      # if there are two files for one name, the first of these wins

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def read_data(file_name):
    """One of the plain files in data/. The names in it are compared in small letters."""
    with open(os.path.join(DATA, file_name), encoding="utf-8") as file:
        return {name.lower(): values for name, values in json.load(file).items()}


# Where a champion's face is in the painting: x and y in per cent, s = its height as a share of the picture.
FACES = read_data("champion_faces.json")
USUAL_FACE = {"x": 55, "y": 28, "s": 0.2}
# A cut-out photo, measured in heads: how wide and high it is (iw, ih), and where the middle of the head is (cx).
# win is the same for a card, as shares of the photo's height or width: its width by its height, the middle and the
# top of the head, and how wide the head is.
HEADS = read_data("photo_heads.json")
USUAL_HEAD = {"iw": 1.93, "cx": 0.96, "ih": 1.73, "cut": False, "win": [1.12, 0.49, 0.015, 0.447]}
# The pro teams' own colours, made dark enough for white words.
TEAM_COLOURS = read_data("pro_team_colours.json")
USUAL_TEAM_COLOUR = "#33445a"


# ── Which files are there ────────────────────────────────────────────────────

def art_folder():
    """Where the pictures are, or "" if there are none. It lies outside the repository, on the volume."""
    return os.environ.get("ART_FOLDER", "")


def show_art():
    """On, unless somebody has switched it off or there is no folder."""
    if "show_art" not in g:
        g.show_art = bool(art_folder()) and site.setting("show_art", "1") == "1"
    return g.show_art


def find_picture(kind, name):
    """The file name of this picture, or None. Capital letters make no difference: Riot writes both
    "Kaisa" and "KogMaw", and nobody can remember which is which."""
    if kind not in ART_FOLDERS:
        raise ValueError(f"Unknown kind of picture: {kind}")
    if not show_art():
        return None
    if "pictures" not in g:
        g.pictures = {}
    if kind not in g.pictures:                           # look into the folder once per page, not once per picture
        g.pictures[kind] = _list_folder(os.path.join(art_folder(), kind))
    return g.pictures[kind].get(name.lower())


def _list_folder(folder):
    """{"jhin": "Jhin.webp", ...}"""
    if not os.path.isdir(folder):
        return {}
    found = {}
    for ending in reversed(ENDINGS):                     # the best ending comes last and stays
        for file_name in os.listdir(folder):
            name, its_ending = os.path.splitext(file_name)
            if its_ending.lower() == ending:
                found[name.lower()] = file_name
    return found


def address(kind, file_name):
    return url_for("auth.art_file", kind=kind, file_name=file_name)


# ── Names ────────────────────────────────────────────────────────────────────

_CHAMP_ALIASES = {
    "Nunu & Willump":  "Nunu",
    "Nunu&Willump":    "Nunu",
    "Wukong":          "MonkeyKing",
    "Renata Glasc":    "Renata",
    "RenataGlasc":     "Renata",
    "Fiddlesticks":    "FiddleSticks",
}


def champ_key(name):
    """A champion's name as Data Dragon writes it in file names."""
    if not name:
        return ""
    if name in _CHAMP_ALIASES:
        return _CHAMP_ALIASES[name]
    key = name.replace("'", "").replace(" ", "").replace(".", "").replace("&", "")
    return _CHAMP_ALIASES.get(key, key)


def file_name_of(name):
    """"Lee Sin" or "GIDEON" -> "leesin", "gideon". Letters and figures only, so it is always a safe file name."""
    return "".join(letter for letter in name.lower() if letter.isalnum())


# ── The three kinds of picture ───────────────────────────────────────────────

def art(kind, name, x=None, y=None, small=False):
    """A champion's painting that fills the box around it, or a plain field of colour if there is none.

    kind is "champions", or another of ART_FOLDERS for a picture that has no special placing. x and y say where
    the face is, in per cent of the picture. For champions they are known, see data/champion_faces.json.
    How large the face is drawn and where it lands is up to the CSS: --z, --tx and --ty.
    """
    key = champ_key(name) if kind == "champions" else name
    file_name = (small and find_picture(kind, f"{key}-small")) or find_picture(kind, key)
    if not file_name:
        return Markup('<span class="art plain" aria-hidden="true"></span>')
    face = FACES.get(key.lower(), USUAL_FACE)
    placing = f"--fx:{face['x'] if x is None else x};--fy:{face['y'] if y is None else y}"
    if x is None:
        placing += f";--fs:{face['s']}"
    return Markup('<span class="art" data-vars="{}" aria-hidden="true"><img src="{}" alt=""{}></span>').format(
        placing, address(kind, file_name), Markup(' loading="lazy"') if small else "")


def photo_of(look):
    """(file name of a player's photo or None, the measurements of his head in it)."""
    name = file_name_of(look["name"])
    if look["shares_name"]:                              # two people called Smash: only smash-dk.webp is surely him
        name = f"{name}-{file_name_of(look['pro_team'])}"
    return find_picture("players", name), HEADS.get(name, USUAL_HEAD)


def _photo(look):
    """A player cut out of his photo, or nothing. CSS: --H the height of his head, --X its middle, --hair its top."""
    file_name, head = photo_of(look)
    if not file_name:
        return ""
    return Markup('<span class="fig" data-vars="--iw:{};--cx:{};--ih:{}"{}><img src="{}" alt="" loading="lazy"></span>').format(
        head["iw"], head["cx"], head["ih"], Markup(" data-cut") if head["cut"] else "", address("players", file_name))


def _logo(short_name):
    """A pro team's logo, or its short name in letters."""
    file_name = find_picture("teams", file_name_of(short_name))
    if not file_name:
        return Markup('<b class="code">{}</b>').format(short_name)
    return Markup('<img class="logo" src="{}" alt="" loading="lazy">').format(address("teams", file_name))


# ── What pages use ───────────────────────────────────────────────────────────

def pic(item, extra_class=""):
    """The picture of ("player", 7) or ("team", 3): a player before the champion he plays most, a team as its logo.

    It fills the place that its class gives it: "tile" in a list, none in a band of two teams, "run" in the table.
    A screen reader skips it, so the name has to stand beside it.
    """
    look = looks().get(item)
    if look is None or not g.get("user"):
        return Markup('<span class="pic {}" aria-hidden="true"></span>').format(extra_class)
    if item[0] == "team":
        return Markup('<span class="pic club {}" data-vars="--team:{}" aria-hidden="true">{}</span>').format(
            extra_class, pro_colour(look["pro_team"]), _logo(look["pro_team"]))

    painting = art("champions", look["champion"], small=True)
    photo = _photo(look)
    if not photo and not find_picture("champions", champ_key(look["champion"])):
        return Markup('<span class="pic club none {}" data-vars="--team:{}" aria-hidden="true"><b class="code">{}</b></span>').format(
            extra_class, pro_colour(look["pro_team"]), look["pro_team"])
    return Markup('<span class="pic {} {}" aria-hidden="true">{}{}</span>').format(
        extra_class, "" if photo else "no-photo", painting, photo)


def looks():
    """{item: {"name", "pro_team", "role", "champion", "shares_name"}} for everybody in the competitions of this league.
    Read once per page. A template that wants a champion by himself: looks()[item].champion"""
    if "looks" not in g:
        g.looks = {}
        if g.get("league"):
            a_year_ago = str(clock.today_utc() - timedelta(days=365))
            g.looks = pro.looks(g.league["id"], a_year_ago)
    return g.looks


def popular(place=0):
    """The champion whom most people in the competitions of this league play most, for the head of a page about nobody
    in particular. place 1 is the next one, and so on, so that not every page before the draft has the same. "" if
    there is no art."""
    if "popular" not in g:
        played = Counter(look["champion"] for look in looks().values() if find_picture("champions", champ_key(look["champion"])))
        g.popular = sorted(played, key=lambda champion: (-played[champion], champion))
    return g.popular[place % len(g.popular)] if g.popular else ""


def pro_colour(short_name):
    """The colour behind a pro team's name or logo. White words can be read on it."""
    return TEAM_COLOURS.get(short_name.lower(), USUAL_TEAM_COLOUR)
