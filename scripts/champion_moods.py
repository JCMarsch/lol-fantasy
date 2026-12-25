"""Work out the colours of a painted page from a champion's painting.

A player's page and the draft room take all their colours from the painting behind the player. This reads the
painting once and writes the colours down. The site only ever reads the finished numbers.

    python scripts/champion_moods.py                 every champion in the art folder that has no colours yet
    python scripts/champion_moods.py Jhin Ezreal     only these, also if they have some
    python scripts/champion_moods.py --all           every champion again

The result goes into data/champion_moods.json, which belongs to the repository. It needs Pillow (pip install pillow).
scripts/fetch_champions.py does the same for a champion that is new, into the art folder.

The colours of a mood:
    ground sunk panel    the page, something set into it, and something lying on it
    pen pen2 mt up dn    written on those three: words, quiet words, the metal as a word, a gain, a loss
    metal glow on        frames and buttons, their lit edge, and the words on them
    line line2           a quiet line, and one that has to be seen, for example around a field
    stock stock2         what a player's card is printed on, at its top and at its foot
    sink sink2 ms        written on the card: words, quiet words, the metal as a word
    day                  true for a bright painting, whose page is light with dark words

Colours are worked out in OKLCH: lightness from 0 to 1, strength from 0 (grey) to about 0.3, and hue in degrees
(30 is red, 90 yellow, 150 green, 260 blue, 330 pink). In it two colours of the same lightness also look equally
light, which is not so with red, green and blue.
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv  # noqa: E402

import pictures  # noqa: E402

try:
    from PIL import Image
except ImportError:
    Image = None

DATA_FILE = Path(pictures.DATA) / "champion_moods.json"
READABLE = 4.6                    # words need 4.5 to 1. A little more, because a colour is rounded when it is stored
VISIBLE = 3.05                    # an edge that has to be seen needs 3 to 1

# Where to look in a painting: the hue of its air and the hue of its light. The exact hue then comes from the
# painting. Without a line here both are guessed, see guess_hues(). Change one if a page looks wrong.
HUES = {
    "Ahri": (265, 25), "Alistar": (300, 95), "Ambessa": (190, 74), "Anivia": (235, 295), "Annie": (48, 75),
    "Ashe": (262, 225), "Aurora": (265, 45), "Azir": (82, 48), "Bard": (75, 88), "Corki": (315, 85),
    "Ezreal": (268, 82), "Gnar": (42, 62), "JarvanIV": (210, 68), "Jayce": (300, 66), "Jhin": (345, 82),
    "KSante": (55, 265), "Karma": (305, 178), "LeeSin": (308, 70), "Lucian": (285, 76), "Lulu": (140, 325),
    "Milio": (172, 45), "MonkeyKing": (285, 60), "Naafiri": (48, 32), "Nautilus": (150, 58), "Neeko": (190, 100),
    "Nocturne": (258, 240), "Orianna": (300, 78), "Pantheon": (82, 66), "Renekton": (95, 84), "Rumble": (45, 78),
    "Ryze": (284, 262), "Seraphine": (12, 285), "Sion": (300, 30), "Varus": (200, 172), "Vi": (200, 88),
    "Viktor": (230, 80), "XinZhao": (305, 80), "Yunara": (300, 278),
    "Janna": (225, 240), "Kindred": (270, 88), "Leona": (75, 50), "Lux": (320, 300), "Nasus": (280, 88),
    "Sejuani": (250, 265), "Sona": (20, 262), "Udyr": (250, 60), "Yorick": (290, 190),
}
# Bright paintings. Their pages are light.
DAY = {"Azir", "Anivia", "Seraphine", "KSante", "Milio", "Yunara", "Leona", "Lux", "Sejuani", "Sona"}
# Paintings whose light is a coral. On cards and buttons it becomes paper and brass; the coral stays in the painting.
CALM = {"Vi", "Ambessa", "Lucian", "XinZhao", "Aurora", "Naafiri", "Orianna"}


# ── Colours ──────────────────────────────────────────────────────────────────
# The two tables of OKLab, by Björn Ottosson: https://bottosson.github.io/posts/oklab/

TO_CONES = np.array([[.4122214708, .5363325363, .0514459929],
                     [.2119034982, .6806995451, .1073969566],
                     [.0883024619, .2817188376, .6299787005]])
TO_LAB = np.array([[.2104542553, .793617785, -.0040720468],
                   [1.9779984951, -2.428592205, .4505937099],
                   [.0259040371, .7827717662, -.808675766]])
FROM_CONES, FROM_LAB = np.linalg.inv(TO_CONES), np.linalg.inv(TO_LAB)


def light_of(rgb):
    """Red, green and blue from 0 to 255 as real amounts of light from 0 to 1."""
    parts = np.asarray(rgb, dtype=float) / 255
    return np.where(parts <= .04045, parts / 12.92, ((parts + .055) / 1.055) ** 2.4)


def lightness_strength_hue(pixels):
    """Three columns of numbers for a list of pixels."""
    lab = np.cbrt(light_of(pixels) @ TO_CONES.T) @ TO_LAB.T
    return lab[:, 0], np.hypot(lab[:, 1], lab[:, 2]), np.degrees(np.arctan2(lab[:, 2], lab[:, 1])) % 360


def colour(lightness, strength, hue):
    """(red, green, blue). A screen cannot show every strong colour. Then it gets weaker until it can."""
    while True:
        lab = np.array([lightness, strength * np.cos(np.radians(hue)), strength * np.sin(np.radians(hue))])
        light = (lab @ FROM_LAB.T) ** 3 @ FROM_CONES.T
        if strength <= .002 or (light.min() > -.002 and light.max() < 1.002):
            break
        strength -= .003
    light = np.clip(light, 0, 1)
    parts = np.where(light <= .0031308, light * 12.92, 1.055 * light ** (1 / 2.4) - .055)
    return tuple(int(round(part * 255)) for part in parts)


def brightness(rgb):
    return float(light_of(rgb) @ [.2126, .7152, .0722])


def contrast(one, other):
    """1 for the same colour, 21 for black on white."""
    darker, lighter = sorted((brightness(one), brightness(other)))
    return (lighter + .05) / (darker + .05)


def readable(lightness, strength, hue, grounds, need=READABLE):
    """The colour nearest to this lightness that can be read on every one of these grounds."""
    step = .01 if brightness(grounds[0]) < .18 else -.01       # on a dark ground words get lighter, on a light one darker
    while True:
        words = colour(lightness, strength, hue)
        if all(contrast(words, ground) >= need for ground in grounds) or not 0 < lightness < 1:
            return words
        lightness += step


# ── Looking at a painting ────────────────────────────────────────────────────

def read_painting(path):
    """Lightness, strength and hue of its pixels. A small copy is enough, and much quicker."""
    with Image.open(path) as picture:
        pixels = np.asarray(picture.convert("RGB").resize((240, 141)))
    return lightness_strength_hue(pixels.reshape(-1, 3))


def distance(hue, other):
    """How far apart two hues are on the circle: 350 and 10 are 20 apart."""
    return np.abs((hue - other + 180) % 360 - 180)


def near(strength, hue, wanted):
    """The hue the painting really has near this one, and how strong it is there."""
    weight = np.where((distance(hue, wanted) < 24) & (strength > .015), strength, 0)
    if weight.sum() == 0:
        return wanted, 0
    angle = np.radians(hue)
    middle = np.degrees(np.arctan2((weight * np.sin(angle)).sum(), (weight * np.cos(angle)).sum())) % 360
    return float(middle), float((weight * strength).sum() / weight.sum())


def amounts(hue, weight):
    """How much of each hue there is, for the hues 0, 10, 20 and so on up to 350."""
    return np.array([weight[distance(hue, middle) < 15].sum() for middle in range(0, 360, 10)])


def guess_hues(lightness, strength, hue):
    """(hue of the air, hue of the light) of a painting nobody has looked at yet."""
    hues = np.arange(0, 360, 10)
    # The air: the most common hue of the darker half. Brown and red are mostly skin and leather, so a cooler hue
    # wins as soon as there is a third as much of it.
    air = amounts(hue, np.where((lightness <= np.median(lightness) + .1) & (strength > .015), strength, 0))
    air[(hues < 110) | (hues > 340)] /= 3
    ground = hues[air.argmax()]
    # The light: the strongest hue of what is bright, but not the same as the air. Gold wins if there is some.
    light = amounts(hue, np.where((lightness > .45) & (strength > .04), strength, 0))
    light[distance(hues, ground) < 40] = 0
    light[(hues >= 60) & (hues <= 90)] *= 3
    return int(ground), int(hues[light.argmax()]) if light.max() > 0 else int(ground)


# ── The mood ─────────────────────────────────────────────────────────────────

def mood_of(path, name=""):
    """{"day": False, "ground": "#432242", ...} for the painting in this file."""
    lightness, strength, hue = read_painting(path)
    day = name in DAY
    air, light = HUES.get(name) or guess_hues(lightness, strength, hue)
    air, air_strength = near(strength, hue, air)
    light, light_strength = near(strength, hue, light)

    if not day and (air > 326 or air < 30):
        air = 326                                                # a wine red page would look like an error. Plum does not
    air_strength = min(max(air_strength, .068), .1)
    light_strength = min(max(light_strength, .1), .105 if light < 36 or light > 330 else .15)     # a rose stays dusty
    if name in CALM:
        light_strength *= .68
    make = _day if day else _night
    found = make(air, air_strength, light, light_strength, .62 if name in CALM else 1)
    return {"day": day} | {key: "#%02x%02x%02x" % rgb for key, rgb in found.items()}


def _night(air, air_strength, light, light_strength, card_strength):
    ground, sunk = colour(.31, air_strength, air), colour(.24, air_strength * .85, air)
    panel = colour(.37, air_strength, air)
    page = [panel, ground, sunk]
    # Cards are pale and warm.
    stock, stock2 = colour(.915, .045 * card_strength, light), colour(.845, .068 * card_strength, light)
    card = [stock2, stock]
    metal, glow = colour(.8, light_strength, light), colour(.91, light_strength * .7, light)
    return {
        "ground": ground, "sunk": sunk, "panel": panel, "stock": stock, "stock2": stock2,
        "pen": readable(.955, .025, light, page, need=8), "pen2": readable(.82, .04, light, page),
        "sink": readable(.2, .03, air, card, need=8), "sink2": readable(.42, .035, air, card),
        "metal": metal, "glow": glow, "on": readable(.18, .03, air, [metal, glow]),
        "mt": readable(.8, light_strength, light, page), "ms": readable(.45, light_strength, light, card),
        "line": colour(.44, air_strength, air), "line2": readable(.6, air_strength, air, page, need=VISIBLE),
        "up": readable(.8, .12, 155, page), "dn": readable(.8, .13, 28, page),
    }


def _day(air, air_strength, light, light_strength, card_strength):
    ground, sunk = colour(.8, air_strength, air), colour(.735, air_strength, air)
    panel = colour(.87, air_strength * .62, air)
    page = [sunk, ground, panel]
    # Cards are the painting's own shadow, with light words.
    stock, stock2 = colour(.275, .05, air), colour(.35, .055, air)
    card = [stock2, stock]
    metal, glow = colour(.4, light_strength, light), colour(.54, light_strength, light)
    return {
        "ground": ground, "sunk": sunk, "panel": panel, "stock": stock, "stock2": stock2,
        "pen": readable(.2, .025, air, page, need=8), "pen2": readable(.36, .04, air, page),
        "sink": readable(.95, .03, light, card, need=8), "sink2": readable(.82, .035, air, card),
        "metal": metal, "glow": glow, "on": readable(.97, .03, air, [glow, metal]),
        "mt": readable(.4, light_strength, light, page), "ms": readable(.82, light_strength, light, card),
        "line": colour(.66, air_strength, air), "line2": readable(.5, air_strength, air, page, need=VISIBLE),
        "up": readable(.42, .12, 155, page), "dn": readable(.45, .13, 28, page),
    }


# ── The file ─────────────────────────────────────────────────────────────────

def paintings(folder):
    """{"Jhin": the path of its painting} for every champion in the art folder."""
    found = {}
    for ending in reversed(pictures.ENDINGS):
        for path in sorted((Path(folder) / "champions").glob(f"*{ending}")):
            if not path.stem.endswith("-small"):
                found[path.stem] = path
    return found


def read_moods(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def write_moods(path, moods):
    """One champion on each line, so that a change is easy to see."""
    lines = [f"  {json.dumps(name)}: {json.dumps(moods[name])}" for name in sorted(moods)]
    half = Path(f"{path}.part")
    half.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8")
    half.replace(path)                                           # in one step, so that a page never reads half a file


def add_new(folder):
    """Colours for champions that are newer than our data file, in moods.json in the art folder, where cards.py finds
    them. scripts/fetch_champions.py calls this. Returns their names."""
    file = Path(folder) / "moods.json"
    moods = read_moods(file)
    known = {name.lower() for name in [*read_moods(DATA_FILE), *moods]}
    added = []
    for name, painting in paintings(folder).items():
        if name.lower() in known:
            continue
        try:
            moods[name] = mood_of(painting, name)
            added.append(name)
        except OSError as error:                                 # not a picture, or a damaged one
            print(f"{name}: no colours. {error}")
    if added:
        write_moods(file, moods)
    return added


def main():
    parser = argparse.ArgumentParser(description="Work out the colours of painted pages.")
    parser.add_argument("names", nargs="*", help="for example Jhin or LeeSin")
    parser.add_argument("--all", action="store_true", help="every champion again, also those that have colours")
    wanted = parser.parse_args()
    load_dotenv()
    if not Image:
        raise SystemExit("This needs Pillow: pip install pillow")
    if not pictures.art_folder():
        raise SystemExit("There is no art folder. Set ART_FOLDER in .env first.")

    here, moods = paintings(pictures.art_folder()), read_moods(DATA_FILE)
    names = [pictures.champ_key(name) for name in wanted.names] or [name for name in here if wanted.all or name not in moods]
    missing = [name for name in names if name not in here]
    for name in names:
        if name in here:
            moods[name] = mood_of(here[name], name)
    write_moods(DATA_FILE, moods)
    print(f"{len(names) - len(missing)} worked out, {len(moods)} in the file.")
    if missing:
        raise SystemExit(f"Not in the art folder: {', '.join(missing)}")


if __name__ == "__main__":
    main()
