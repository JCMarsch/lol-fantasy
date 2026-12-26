"""Crests in a real browser: both ways of drawing give the same, and the page where a manager chooses one."""

import base64
import json

import pytest

import app as app_module
import crests
import helpers
from database import connection as db
from database import users
from services import crest_pictures, team_crests
from tests.test_crests import JPEG, RECIPE, png

NOW = "2027-01-01T00:00:00Z"
PAGE = "/your-team/crest"
BIG = "document.getElementById('big').innerHTML"


def worn(team_id=1):
    return crests.chosen_by(next(team for team in users.teams_in(1) if team["id"] == team_id))


def choose_file(page, code):
    """As if somebody had picked a file. code = JavaScript that gives a Blob."""
    page.run("(async () => { const box = new DataTransfer(); const blob = await (" + code + ")();"
             " box.items.add(new File([blob], 'holiday.jpg', { type: blob.type })); const input = document.getElementById('file');"
             " input.files = box.files; input.dispatchEvent(new Event('change', { bubbles: true })); })()")


def a_file(data, kind="image/png"):
    return (f"async () => new Blob([Uint8Array.from(atob('{base64.b64encode(data).decode()}'), one => one.charCodeAt(0))],"
            f" {{ type: '{kind}' }})")


# Dots of any colour, so it can't be packed small. 2400 by 1200 is what a phone could send
PHOTO = """async () => { const canvas = document.createElement('canvas'); canvas.width = 2400; canvas.height = 1200;
    const brush = canvas.getContext('2d'), dots = brush.createImageData(2400, 1200);
    for (let i = 0; i < dots.data.length; i++) dots.data[i] = i % 4 === 3 ? 255 : Math.random() * 255;
    brush.putImageData(dots, 0, 0); return new Promise(done => canvas.toBlob(done, 'image/png')); }"""


def test_the_page_and_the_draft_room_draw_the_same(website, enter):
    """Every sign on every frame that suits it, and every letter, at the sizes that are in use. And the usual crest, and a picture."""
    kits = [("blue", "tally"), ("clay", "halves", {"picture": "/l/1/crests/1/ab.png"})]
    for number, frame in enumerate(crests.FRAMES):
        colours = crests.PIECES["good"][number * 20].split()
        kits += [("blue", "tally", {"frame": frame, "sign": sign, "letters": "", "colours": colours})
                 for sign in crests.SIGNS if frame in crests.SIGNS[sign]["frames"]]
    words = ["WWW", "I", "MWM", "IJ", "SMC", "K9", "10", "AVY"] + [one + other for one, other in zip(crests.LETTERS, reversed(crests.LETTERS))]
    kits += [("blue", "tally", {**RECIPE, "frame": frame, "sign": "", "letters": word}) for frame in crests.WAYS for word in words]
    page = enter(website(), 1, path=PAGE)
    with app_module.create_app().test_request_context():
        files = {"icons": helpers.url_for("static", filename="img/icons.svg"), "shield": helpers.SHIELD, "crests": crests.for_scripts()}
        for size in (24, 25, 35, 45, 60, 138):
            by_python = [str(helpers.crest(kit, size)) for kit in kits]
            by_script = page.run(f"{json.dumps(kits)}.map(kit => Rifty.crest(kit, {size}, {json.dumps(files)}))")
            assert by_script == by_python, size


def test_a_crest_is_in_the_draft_room_and_stays_without_a_signal(website, enter):
    site = website()
    team_crests.save_recipe(1, 1, RECIPE, NOW)
    team_crests.save_picture(1, 2, png(), NOW)
    room = enter(site, 1)
    room.wait_for("document.querySelector('.crest.own use[href*=\"#sign-wolf\"]')")
    room.wait_for(f"document.querySelector('.crest image[href=\"{worn(2)['picture']}\"]')")
    room.wait_for("document.getElementById('sign-wolf')")                         # the page has its own copy of the pieces
    assert room.order("trouble") == []


def test_build_one_by_thumb(website, enter):
    page = enter(website(), 1, path=PAGE, width=360)
    assert page.run("document.getElementById('save').disabled")
    page.tap('[data-ready="0"]')
    page.tap("[data-way=build]")
    page.tap("[data-part=sign]")
    page.tap("label:has([name=sign][value=crown])")
    page.tap("[data-part=colours]")
    page.tap("label:has([name=colour2][value=wine])")
    seen = page.run(BIG)
    assert "#sign-crown" in seen and "c2-wine" in seen
    assert page.run("document.documentElement.scrollWidth") == 360
    page.run("document.getElementById('big').dataset.old = 'yes'")
    page.tap("#save")
    page.wait_for("document.getElementById('big') && !document.getElementById('big').dataset.old")
    assert worn()["sign"] == "crown" and worn()["letters"] == "" and worn()["colours"][1] == "wine"
    assert "#sign-crown" in page.run(BIG) and page.order("trouble") == []


def test_letters_take_the_place_of_the_sign_and_back(website, enter):
    """And a frame that doesn't suit what is chosen is not offered, and not kept."""
    page = enter(website(), 1, path=PAGE, width=360)
    offered = ("[...document.querySelectorAll('[name=frame]')].filter(one => !one.closest('label').hidden).map(one => one.value)")
    page.tap("[data-way=build]")
    page.tap("label:has([name=sign][value=wolf])")
    assert page.run(offered) == [frame for frame in crests.FRAMES if frame in crests.SIGNS["wolf"]["frames"]]
    page.tap("[data-part=frame]")
    page.tap("label:has([name=frame][value=hexagon])")
    page.tap("[data-part=letters]")
    page.order("type", where="[name=letters]", text="s7-")
    seen = page.run(BIG)
    assert "#letter-S" in seen and "#letter-7" in seen and "#sign-" not in seen and "hexagon" not in seen
    assert page.run(offered) == [frame for frame in crests.FRAMES if frame in crests.WAYS]
    page.tap("#save")
    page.wait_to_see("Saved.")
    assert worn()["letters"] == "S7" and worn()["sign"] == "" and worn()["frame"] in crests.WAYS
    page.tap("[data-part=sign]")
    page.tap("label:has([name=sign][value=fangs])")
    assert "#sign-fangs" in page.run(BIG) and "#letter-" not in page.run(BIG)
    assert page.run("document.querySelector('[name=letters]').value") == "" and page.order("trouble") == []


def test_everything_can_be_reached_with_the_keyboard(website, enter):
    page = enter(website(), 1, path=PAGE, phone=False)
    page.run("document.querySelector('[data-way=build]').focus()")
    page.order("press", key="Enter")
    page.order("press", key="Tab")                       # Upload
    page.order("press", key="Tab")                       # Sign
    assert page.run("document.activeElement.dataset.part") == "sign"
    page.tap("[data-part=frame]")
    page.run("document.querySelector('[name=frame]:checked').focus()")
    before = page.run("document.querySelector('[name=frame]:checked').value")
    page.order("press", key="ArrowRight")
    after = page.run("document.querySelector('[name=frame]:checked').value")
    assert after != before and f"#frame-{after}" in page.run(BIG)
    assert crests.FRAMES[after]["label"] in page.sees("#say")
    page.order("press", key="Enter")                     # sends the form, as in every other form
    page.wait_to_see("Saved.")
    assert worn()["frame"] == after


def test_surprise_me_always_gives_something_that_can_be_saved(website, enter):
    page = enter(website(), 1, path=PAGE)
    seen = set()
    for _ in range(25):
        page.tap("#surprise")
        recipe = page.run("(() => { const form = new FormData(document.getElementById('build-form')); return {"
                          "frame: form.get('frame'), sign: form.get('sign') || '', letters: form.get('letters'),"
                          "colours: [form.get('colour1'), form.get('colour2'), form.get('colour3')]}; })()")
        assert crests.check(recipe) == recipe
        seen.add(json.dumps(recipe))
    assert len(seen) > 8
    page.tap("#save")
    page.wait_to_see("Saved.")
    assert worn() == recipe


def test_a_large_photo_is_made_small_and_square_before_it_is_sent(website, enter):
    page = enter(website(), 1, path=PAGE)
    page.tap("[data-way=upload]")
    choose_file(page, PHOTO)
    page.wait_for("!document.getElementById('save').disabled")
    assert 'href="data:image/' in page.run(BIG)
    page.tap("[data-cut=whole]")
    page.tap("[data-cut=fill]")
    page.wait_for("document.getElementById('file').files[0].size <= 204800")
    page.tap("#save")
    page.wait_to_see("Saved.")
    stored = db.one("SELECT picture, file_name FROM team_crests WHERE league_id = 1 AND fantasy_team_id = 1")
    assert stored["file_name"].endswith((".webp", ".jpg")) and len(stored["picture"]) <= crest_pictures.MOST_BYTES
    page.wait_for("document.querySelector('.crest image').getBoundingClientRect().width > 0")
    size = page.run("(async () => { const picture = new Image(); picture.src = document.querySelector('.crest image').href.baseVal;"
                    " await picture.decode(); return [picture.naturalWidth, picture.naturalHeight]; })()")
    assert size == [512, 512] and page.order("trouble") == []
    page.tap("[data-way=upload]")
    page.tap("[value=remove]")
    page.wait_to_see("The picture is gone")
    assert worn() is None


@pytest.mark.parametrize("data", [b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"<!doctype html>", JPEG[:300]])
def test_what_is_not_a_picture_is_said_at_once(website, enter, data):
    page = enter(website(), 1, path=PAGE)
    page.tap("[data-way=upload]")
    choose_file(page, a_file(data))
    page.wait_to_see("This is not a picture that works here")
    assert page.run("document.getElementById('save').disabled") and page.run("document.getElementById('file').files.length") == 0


def test_the_table_shows_every_crest_before_the_draft(website, enter):
    """The light of a row once lay on top of it."""
    page = enter(website(), 1, path="/table")
    layers = page.run("[...document.querySelectorAll('.band .pics .crest')].map(crest => getComputedStyle(crest).zIndex)")
    assert layers == ["1"] * len(users.teams_in(1))
