"""How a fantasy team's crest is drawn: the usual one, one that somebody built, or a picture they uploaded.

The pieces are in static/img/crests.svg, each in a box of 100 by 100, painted with three colours that it is given: --c1 is
the main one, --c2 the dark one behind and between, --c3 the rim around everything.

    <symbol id="frame-NAME">         what stands behind
    <symbol id="sign-NAME">          the animal or thing on it
    <symbol id="letter-A">           one letter. "letter-A-edge" is what lies under it: its rim, and the dark line inside
                                     that. "letter-A-block" is its shadow, for letters without a frame
    <symbol id="slim-A">             the same letter, narrow, for words like WWW

data/crests.json says what there is to choose from. A test checks that it and the drawing fit together.

    frames     [{"name", "label", "sign"}]. "sign" says where a sign stands on it: left, top, how large. null = only for letters
    signs      [{"name", "label", "group", "frames", "orbit"}]. "frames" are those that suit it. "orbit" is its own place in
               the frame called orbit, because there each one has to miss the ring in another way
    ways       how letters stand on a frame: the middle, how wide and high they may be (one letter alone: "high_alone"), how
               much they lean, how steeply they fold in the middle, and if they have a shadow. A frame without one is only
               for signs
    sizes      for each letter how wide it is, and how much room it leaves at its left and right, at 20 heights from the top
               to the foot. So an A can move closer to a V
    paints     what the three colours are called on the page
    colours    [{"name", "label", "hex", "use"}]. use = [1, 3] if it is good as the first and the third colour
    good       the three colours together that can be told apart from far away
    faint      those of them that are too pale for letters and for the frame called orbit, where the first colour lies on the third
    ready      [{"name", "frame", "sign", "colours"}], ready-made ones. With "initials": true in place of a sign it gets the
               first letters of the team's name

A built crest is stored as a recipe with just the names in it. It has a sign or letters, never both:

    {"frame": "ring", "sign": "wolf", "letters": "", "colours": ["gold", "night", "white"]}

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
WAYS = {one["frame"]: one for one in PIECES["ways"]}
LETTERS = [letter for letter in PIECES["sizes"]["letter"] if len(letter) == 1]
MOST_LETTERS = 3
SMALL = 32                                               # below this a frame only makes the sign on it too small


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
        raise CrestError(f"Up to {MOST_LETTERS} letters or figures, from A to Z and 0 to 9.")
    if not sign and not letters:
        raise CrestError("Choose a sign or type a letter.")
    if letters:
        sign = ""                                        # without JavaScript a form can have both. Typing is the clearer wish
    if frame not in (WAYS if letters else SIGNS[sign]["frames"]):
        raise CrestError(f"That frame doesn't suit {'letters' if letters else 'this sign'}. Choose another one.")
    if len(colours) != 3 or any(colour not in COLOURS or number not in COLOURS[colour]["use"]
                                for number, colour in enumerate(colours, 1)):
        raise CrestError("Choose three colours.")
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
    inside = _letters(chosen, pieces) if chosen["letters"] else _sign(chosen, size, pieces)
    return box.format(colour_classes(chosen["colours"]), size, round(size * 1.1), inside)


def colour_classes(colours):
    """The page may have no style="..." in it, so each colour is a class, see colour_css()."""
    return "".join(f" c{number}-{colour}" for number, colour in enumerate(colours, 1))


def _use(pieces, name, x=0, y=0, large=100):
    return Markup('<use href="{}#{}" x="{}" y="{}" width="{}" height="{}"/>').format(
        pieces, name, _number(x), _number(y), _number(large), _number(large))


def _sign(recipe, size, pieces):
    frame = recipe["frame"] if size >= SMALL else "none"
    x, y, large = SIGNS[recipe["sign"]]["orbit"] if frame == "orbit" else FRAMES[frame]["sign"]
    behind = _use(pieces, f"frame-{frame}") if frame != "none" else Markup("")
    return behind + _use(pieces, f"sign-{recipe['sign']}", x, y, large)


LETTER_HIGH = 0.74                                       # a letter in its box. Measures in "sizes" are for one that is 100 high


def _letters(recipe, pieces):
    """The rims of all letters lie under the faces of all letters, so that two can stand close together."""
    way = WAYS[recipe["frame"]]
    word = list(recipe["letters"])
    if word == ["I"]:
        word = ["I-alone"]                               # with bars at its head and foot, or nobody knows what it is
    cut, spots, wide = "letter", *_spaced(word, "letter", 8.5)
    if wide > 190:
        cut, spots, wide = "slim", *_spaced(word, "slim", 7.5)

    # As large as they may be. 17 and 117 leave room for the rim, and leaning letters need more width
    most_high = way["high_alone"] if len(word) == 1 else way["high"]
    scale = min(way["wide"] / ((wide + 100 * way["lean"] + 17) * LETTER_HIGH), most_high / (117 * LETTER_HIGH))
    left = way["across"] - (wide * LETTER_HIGH / 2 - way["lean"] * 37) * scale
    top = way["down"] - 39 * scale
    place = Markup("matrix({} 0 {} {} {} {})").format(_number(scale, 4), _number(-way["lean"] * scale, 4), _number(scale, 4),
                                                       _number(left, 2), _number(top, 2))

    def layer(end):
        row = Markup("").join(
            _use(pieces, f"{cut}-{letter}{end}", (x + PIECES["sizes"][cut][letter]["wide"] / 2) * LETTER_HIGH - 50, -8) for letter, x in spots)
        return Markup('<g transform="{}">{}</g>').format(place, row)

    drawn = _use(pieces, f"frame-{recipe['frame']}") if recipe["frame"] != "none" else Markup("")
    if not way["fold"]:
        return drawn + (layer("-block") if way["block"] else Markup("")) + layer("-edge") + layer("")

    # Folded in the middle: each half is drawn through a window that hides the other one. The left window reaches a little
    # under the right one, or a hair of the plate shows along the fold.
    for end in ("-edge", ""):
        for x, room, slope, down in ((0, 50.6, way["fold"], 0), (50, 50, -way["fold"], 100 * way["fold"])):
            drawn += Markup('<svg x="{}" y="0" width="{}" height="100" viewBox="{} 0 {} 100"><g transform="matrix(1 {} 0 1 0 {})">{}</g></svg>'
                            ).format(x, _number(room), x, _number(room), _number(slope, 4), _number(down), layer(end))
    return drawn


def _spaced(word, cut, gap):
    """[(letter, where it begins)] and how wide all are together, where a letter is 100 high."""
    sizes, x, spots = PIECES["sizes"][cut], 0, []
    for number, letter in enumerate(word):
        if number:
            before = sizes[word[number - 1]]
            free = min(right + left for right, left in zip(before["right"], sizes[letter]["left"]))
            x += before["wide"] + gap - min(free, 26)
        spots.append((letter, x))
    return spots, x + sizes[word[-1]]["wide"]


def _number(value, places=1):
    """Rounded as JavaScript does it, with no ".0" at the end."""
    whole = 10 ** places
    return f"{math.floor(value * whole + 0.5) / whole:g}"


# ── For the browser ──────────────────────────────────────────────────────────

def for_scripts():
    """What static/js/crest.js has to know."""
    return {"pieces": url_for("static", filename="img/crests.svg"), "small": SMALL, "ways": WAYS, "sizes": PIECES["sizes"],
            "frames": {name: frame["sign"] for name, frame in FRAMES.items()},
            "signs": {name: {"orbit": sign["orbit"], "frames": sign["frames"]} for name, sign in SIGNS.items()}}


def colour_css():
    """Three classes for each colour: .c1-navy makes it the first colour of a crest, and so on."""
    return "".join(f".c{number}-{one['name']}{{--c{number}:{one['hex']}}}\n" for one in PIECES["colours"] for number in (1, 2, 3))


# Goes behind the address of the colours, so that a browser that has kept old ones asks for the new ones.
COLOUR_MARK = hashlib.sha256(colour_css().encode()).hexdigest()[:8]
