"""How a fantasy team's crest is drawn: the usual one, one that somebody built, or a picture they uploaded.

The pieces are in static/img/crests.svg, each in a box of 100 by 100, painted with three colours that it is given:

    <symbol id="frame-NAME">     what stands behind
    <symbol id="sign-NAME">      the animal or thing on it
    <symbol id="letter-A">       one letter

data/crests.json says what there is to choose from. A test checks that it and the drawing fit together.

    frames     [{"name", "label", "places"}]. "places" may be missing. It says where things go on this frame, if the
               usual places below do not suit it. One called "none" is an empty drawing, for a sign that stands alone
    signs      [{"name", "label", "group"}]
    letters    {"A": 71, ...}: how wide each letter is drawn, in hundredths of its box. It stands in the middle of it
    letter_height   how high the letters are drawn, in hundredths of the box, also in the middle
    paints     what the three colours are for, as the page calls them. For the artist: --c1 is the main colour, of the edge
               and the body of a sign, --c2 lies behind a sign and in its shadows, --c3 is for the lines and the letters
    colours    [{"name", "label", "hex"}]
    ready      [{"name", "frame", "sign", "letters", "colours"}], ready-made ones. "sign" and "letters" may be missing.
               With "initials": true it gets the first letters of the team's name

A built crest is stored as a recipe with just the names in it:

    {"frame": "shield", "sign": "wolf", "letters": "SMC", "colours": ["gold", "navy", "white"]}

static/js/crest.js draws the same in the browser, for the draft room and for the page where you choose. If you change
one, change the other: tests/browser/test_crests.py compares them.
"""

import hashlib
import json
import math
import unicodedata

from flask import url_for
from markupsafe import Markup

from pictures import DATA

with open(f"{DATA}/crests.json", encoding="utf-8") as file:
    PIECES = json.load(file)

FRAMES = {one["name"]: one for one in PIECES["frames"]}
SIGNS = {one["name"]: one for one in PIECES["signs"]}
COLOURS = {one["name"]: one for one in PIECES["colours"]}
LETTERS = PIECES["letters"]
MOST_LETTERS = 3

# Where things go, in hundredths of the box: the middle across and down, how wide and how high they may be.
PLACES = {
    "sign": [50, 49, 60, 60],                            # a sign alone
    "letters": [50, 49, 60, 40],                         # letters alone
    "sign_above": [50, 40, 50, 50],                      # and both together
    "letters_below": [50, 77, 48, 17],
}


class CrestError(Exception):
    """str(error) is a sentence for the person who made it."""


# ── What a team has chosen ───────────────────────────────────────────────────

def chosen_by(team):
    """What helpers.kits_of() puts into the kit of a team: a recipe, {"picture": its address}, or None for the usual
    crest. team = a row of users.teams_in(). A plain address, because this is also asked for outside a page."""
    if team["crest_picture"]:
        return {"picture": f"/l/{team['league_id']}/crests/{team['id']}/{team['crest_picture']}"}
    return stored_recipe(team)


def stored_recipe(team):
    """None also if a piece of it no longer exists, because the drawings have changed since."""
    try:
        return check(json.loads(team["crest_recipe"])) if team["crest_recipe"] else None
    except CrestError:
        return None


def check(recipe):
    """A clean copy of the recipe, or a CrestError. Everything in it has to be on one of the lists above."""
    frame, sign, letters, colours = (recipe.get(key) or "" for key in ("frame", "sign", "letters", "colours"))
    letters = "".join(str(letters).split()).upper()
    if frame not in FRAMES:
        raise CrestError("Choose a frame.")
    if sign and sign not in SIGNS:
        raise CrestError("That sign isn't there any more. Choose another one.")
    if len(letters) > MOST_LETTERS or any(letter not in LETTERS for letter in letters):
        raise CrestError(f"Up to {MOST_LETTERS} letters, from A to Z.")
    if not sign and not letters:
        raise CrestError("Choose a sign or type a letter.")
    if len(colours) != 3 or any(colour not in COLOURS for colour in colours):
        raise CrestError("Choose three colours.")
    if len(set(colours)) == 1:
        raise CrestError("With one colour only, nothing can be seen. Choose another one too.")
    return {"frame": frame, "sign": sign, "letters": letters, "colours": list(colours)}


def initials(name):
    """What goes on a crest for this team: "Smite Club" -> "SC", "Rumblers" -> "R", "Équipe" -> "E"."""
    plain = unicodedata.normalize("NFD", name)           # takes the accent off its letter, and only the letter counts
    words = ["".join(letter for letter in word.upper() if letter in LETTERS) for word in plain.split()]
    return "".join(word[0] for word in words if word)[:MOST_LETTERS]


def ready_made(team_name):
    """[(name, recipe)] of all ready-made ones. Those with letters get this team's."""
    found = []
    for one in PIECES["ready"]:
        recipe = {key: one.get(key, "") for key in ("frame", "sign", "letters", "colours")}
        if one.get("initials"):
            recipe["letters"] = initials(team_name)
        if recipe["sign"] or recipe["letters"]:          # a name like "2!" has no letters to show
            found.append((one["name"], recipe))
    return found


# ── Drawing one ──────────────────────────────────────────────────────────────

def drawing(chosen, size):
    """The <svg> of a recipe or of an uploaded picture. It takes as much room as the usual crest, so pages need not care."""
    box = Markup('<svg class="crest own{}" width="{}" height="{}" viewBox="0 0 100 100" aria-hidden="true">{}</svg>')
    if "picture" in chosen:
        inside = Markup('<image href="{}" width="100" height="100"/>').format(chosen["picture"])
        return box.format("", size, round(size * 1.1), inside)
    pieces = url_for("static", filename="img/crests.svg")
    inside = Markup("").join(
        Markup('<use href="{}#{}" x="{}" y="{}" width="{}" height="{}"/>').format(pieces, name, _number(x), _number(y), _number(wide), _number(wide))
        for name, x, y, wide in _layout(chosen))
    return box.format(colour_classes(chosen["colours"]), size, round(size * 1.1), inside)


def colour_classes(colours):
    """The page may have no style="..." in it, so each colour is a class, see colour_css()."""
    return "".join(f" c{number}-{colour}" for number, colour in enumerate(colours, 1))


def _layout(recipe):
    """[(the piece, left, top, how large)], from the back to the front."""
    places = {**PLACES, **FRAMES[recipe["frame"]].get("places", {})}
    both = recipe["sign"] and recipe["letters"]
    pieces = [(f"frame-{recipe['frame']}", 0, 0, 100)]
    if recipe["sign"]:
        across, down, wide, high = places["sign_above" if both else "sign"]
        large = min(wide, high)
        pieces.append((f"sign-{recipe['sign']}", across - large / 2, down - large / 2, large))
    if recipe["letters"]:
        across, down, wide, high = places["letters_below" if both else "letters"]
        widths = [LETTERS[letter] for letter in recipe["letters"]]
        large = min(high / PIECES["letter_height"], wide / sum(widths)) * 100
        left = across - sum(widths) * large / 200
        for letter, width in zip(recipe["letters"], widths):
            middle = left + width * large / 200
            pieces.append((f"letter-{letter}", middle - large / 2, down - large / 2, large))
            left += width * large / 100
    return pieces


def _number(value):
    """One figure after the point, rounded as JavaScript does it, and no ".0"."""
    return f"{math.floor(value * 10 + 0.5) / 10:g}"


# ── For the browser ──────────────────────────────────────────────────────────

def for_scripts():
    """What static/js/crest.js has to know."""
    return {"pieces": url_for("static", filename="img/crests.svg"), "places": PLACES, "letters": LETTERS,
            "letter_height": PIECES["letter_height"],
            "frames": {name: frame.get("places", {}) for name, frame in FRAMES.items()}}


def colour_css():
    """Three classes for each colour: .c1-navy makes it the first colour of a crest, and so on."""
    return "".join(f".c{number}-{one['name']}{{--c{number}:{one['hex']}}}\n" for one in PIECES["colours"] for number in (1, 2, 3))


# Goes behind the address of the colours, so that a browser that has kept old ones asks for the new ones.
COLOUR_MARK = hashlib.sha256(colour_css().encode()).hexdigest()[:8]
