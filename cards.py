"""The player card, the small window it is made of, and the pages that are a painting.

Everything a card or a painting needs is worked out here, once, as one dictionary: the look of a player or a pro
team. templates/_shared/cards.html draws it on the server and static/js/card.js in the browser, both with the same
markup. So the draft room can show another player without asking the server for anything but his look.

    card_look(("player", 7))["name"]            "Faker"
    card_look(("team", 3), lead=("player", 7))  a pro team, with the painting of its best player behind it

What is in a look:
    kind            "player", "team" or "champion"
    name, code      "Faker", and his pro team's short name, "T1"
    champion        whose painting it is, as Data Dragon writes it: the one he plays most. "" for nobody
    stand_in        True if he has not played yet, so the painting is only one that goes with his role
    painting, painting_small, photo, logo       addresses, or "" if there is no such picture
    logo_on         "light" if the logo can be read on the pale card, "dark" if it needs a dark plate
    photo_cut       True for a photo that ends at his shoulder, so his edge has to be the edge of the page
    initials        two letters, for when there is no picture at all
    face_vars, head_vars, name_vars, team_vars  numbers and colours for the CSS, see static/css/card.css
    mood            which of the moods the page wears

A mood is the set of colours that goes with a painting. scripts/champion_moods.py works them out and explains them.
"""

import json
import os
import re

from flask import g

import pictures

with open(os.path.join(pictures.DATA, "letter_widths.json"), encoding="utf-8") as file:
    LETTERS = json.load(file)                 # each letter of the typeface, in ems, set narrow, normal and wide
MOODS = pictures.read_data("champion_moods.json")
USUAL_MOOD = "karma"
# What people call a pro team, where its full name is too long for a card.
TEAM_NAMES = pictures.read_data("pro_team_names.json")
# A painting for somebody who has not played yet.
ROLE_CHAMPIONS = {"Top": "Renekton", "Jungle": "LeeSin", "Mid": "Ahri", "ADC": "Ezreal", "Support": "Lulu"}


# ── Looks ────────────────────────────────────────────────────────────────────

def card_look(item, lead=None):
    """The look of ("player", 7) or ("team", 3). lead: a pro team's best player, whose painting it borrows."""
    known = pictures.looks().get(item)
    if known is None:
        known = {"name": "Unknown", "pro_team": "", "champion": "", "role": "", "shares_name": False}
    if item[0] == "team":
        return _team_look(known, pictures.looks().get(lead) or _somebody_of(known["pro_team"]))
    return _player_look(known)


def champion_look(name):
    """A champion alone, for a line about one game."""
    look = _look("champion", name, "")
    return look | _painting(name, "")


def _player_look(known):
    look = _look("player", known["name"], known["pro_team"]) | _painting(known["champion"], known["role"])
    file_name, head = pictures.photo_of(known) if g.get("user") else ("", None)
    if file_name:
        shape, middle, top, width = head["win"]
        look |= {"photo": pictures.address("players", file_name), "photo_cut": head["cut"],
                 "head_vars": f"--a:{shape};--x:{middle};--t:{top};--hw:{width}"}
    return look


def _team_look(known, best):
    code = known["pro_team"]
    look = _look("team", _team_name(known["name"], code), code)
    if best:
        look |= _painting(best["champion"], best["role"])
    if not g.get("user"):
        return look
    # gen-badge.webp is the badge alone in dark colours, for the pale card. gen.webp is drawn for a dark ground.
    file_name = pictures.file_name_of(code)
    badge, logo = pictures.find_picture("teams", f"{file_name}-badge"), pictures.find_picture("teams", file_name)
    if badge or logo:
        look |= {"logo": pictures.address("teams", badge or logo), "logo_on": "light" if badge else "dark"}
    return look


def _look(kind, name, code):
    """A look without any picture. The rest is added to it."""
    return {"kind": kind, "name": name, "code": code, "initials": initials(name), "champion": "", "stand_in": False,
            "painting": "", "painting_small": "", "photo": "", "photo_cut": False, "logo": "", "logo_on": "light",
            "face_vars": "", "head_vars": "", "name_vars": name_vars(name), "team_vars": f"--team:{pictures.pro_colour(code)}",
            "mood": USUAL_MOOD}


def _painting(champion, role):
    """The parts of a look that belong to the painting: his champion's, or if there is none, one for his role."""
    for name in (pictures.champ_key(champion), ROLE_CHAMPIONS.get(role, "")):
        big = pictures.find_picture("champions", name) if name else None
        if not big:
            continue
        small = pictures.find_picture("champions", f"{name}-small") or big
        return {"champion": name, "stand_in": name != pictures.champ_key(champion), "mood": _mood_name(name),
                "face_vars": _face_vars(name), "painting": pictures.address("champions", big),
                "painting_small": pictures.address("champions", small)}
    # No art at all. The page still wears the colours of his champion.
    return {"mood": _mood_name(pictures.champ_key(champion) or ROLE_CHAMPIONS.get(role, ""))}


def _face_vars(name):
    """Where the champion's face is in the painting and how tall it is, as shares of the painting."""
    face = pictures.FACES.get(name.lower(), pictures.USUAL_FACE)
    across, down, height = face.get("win") or (face["x"] / 100, face["y"] / 100, face["s"])
    return f"--fx:{across};--fy:{down};--fh:{height}"


def _somebody_of(code):
    """Any player of this pro team who has a champion, if the page did not say who is its best."""
    for (kind, _), known in pictures.looks().items():
        if kind == "player" and known["pro_team"] == code and known["champion"]:
            return known
    return None


# ── Names ────────────────────────────────────────────────────────────────────

def _team_name(name, code):
    """What stands on the card of a pro team: Hanwha, not Hanwha Life Esports."""
    return TEAM_NAMES.get(code.lower()) or (name if len(name) <= 10 else code)


def initials(name):
    """BrokenBlade is BB, Hans Sama is HS, Faker is F."""
    return "".join(re.findall(r"[A-Z0-9]", name))[:2] or name[:1].upper()


def name_vars(name):
    """How a name is set, so that every name fills its line and none is cut off.

    On a card the letters are 15.5% of the caption's width tall, on a thin card 21.5%, and the name may fill 86 or
    88% of it. --w is how wide the name is when it stands behind the player's head on a painted page, in ems.
    """
    narrow, normal, wide = (_width(name, cut) for cut in range(3))
    cut, shrink = _fit(narrow, normal, wide, 86 / 15.5)
    thin_cut, thin_shrink = _fit(narrow, normal, wide, 88 / 21.5)
    behind = normal + (wide - normal) * .6 - .02 * len(name)        # that name is set 115% wide, and a little tighter
    return (f"--name-cut:{cut}%;--name-fit:{shrink};--thin-cut:{thin_cut}%;--thin-fit:{thin_shrink};--w:{behind:.3f}")


def _width(name, cut):
    """In ems. cut 0 is set 75% wide, 1 is 100% and 2 is 125%. A letter we have not measured counts as an n."""
    return sum(LETTERS.get(letter, LETTERS["n"])[cut] - .012 for letter in name)


def _fit(narrow, normal, wide, room):
    """(how wide to set the name in per cent, how much to shrink it if even the narrowest is too long)."""
    if room >= wide:
        return 112, 1
    if room >= normal:
        return min(112, int(100 + 25 * (room - normal) / (wide - normal))), 1
    if room >= narrow:
        return int(75 + 25 * (room - narrow) / (normal - narrow)), 1
    return 75, round(room / narrow, 3)


# ── Form ─────────────────────────────────────────────────────────────────────

def form_of(facts):
    """"up" if his last three games were 15% better than his own average, "down" if 15% worse, else "steady".
    facts is what projections.details() gives for him. Under five games nobody is in form yet."""
    if facts["games"] < 5 or not facts["average"] or facts["average"] <= 0:
        return "steady"
    last_three = sum(facts["last"][-3:]) / 3
    if last_three >= facts["average"] * 1.15:
        return "up"
    return "down" if last_three <= facts["average"] * .85 else "steady"


# ── Moods ────────────────────────────────────────────────────────────────────

def _mood_name(champion):
    return champion.lower() if _colours(champion) else USUAL_MOOD


def _colours(champion):
    """The colours of a champion's painting, or None. One that is newer than our data file may have some in the art
    folder: scripts/fetch_champions.py puts them there."""
    return MOODS.get(champion.lower()) or _new_moods().get(champion.lower())


def _new_moods():
    """Read once per page."""
    if "new_moods" not in g:
        g.new_moods = {}
        path = os.path.join(pictures.art_folder(), "moods.json")
        if pictures.art_folder() and os.path.exists(path):
            with open(path, encoding="utf-8") as moods_file:
                g.new_moods = {name.lower(): colours for name, colours in json.load(moods_file).items()}
    return g.new_moods


def mood(name):
    """{"day", "vars", "sunk"}: is it a light page, its colours for the CSS, and the one behind the header.
    An unknown name gets the usual mood, so a page always has colours that can be read."""
    colours = _colours(name) or MOODS[USUAL_MOOD]
    names = [key for key in colours if key != "day"]
    return {"day": colours["day"], "sunk": colours["sunk"], "vars": ";".join(f"--{key}:{colours[key]}" for key in names)}


def moods_of(some_looks):
    """{name: mood} for a script that changes the painting: the draft room hands it over together with the looks."""
    return {name: mood(name) for name in {look["mood"] for look in some_looks}}
