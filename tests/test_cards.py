"""The player card and the painted pages: what is in a look, the colours, and that the browser draws what the server draws."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from flask import g, get_template_attribute, render_template_string

import cards
import pictures
from database import connection as db
from database import users
from helpers import form_bars
from scripts import champion_moods, fetch_champions
from services import picture_files, projections
from tests.test_pictures import JPG, PNG, art_folder, files_in, make_zip, on_a_page, player_item, put  # noqa: F401
from tests.website import sign_in

ROOT = Path(__file__).resolve().parent.parent
EVERYBODY = [None, 91, 90, 3, 2, 92, 1]            # signed out, stranger, member, manager, commissioner, another one, admin


def team_item(name):
    return "team", db.one("SELECT id FROM pro_teams WHERE short_name = ?", (name,))["id"]


def plays(item, champion):
    """Whatever he really played, now it is this champion."""
    pictures.looks()[item]["champion"] = champion


# ── What is in a look ────────────────────────────────────────────────────────

def test_the_look_of_a_player(on_a_page, art_folder):
    put(art_folder, "champions/Azir.jpg", "champions/Azir-small.webp", "players/faker.webp")
    faker = player_item("Faker")
    plays(faker, "Azir")
    look = cards.card_look(faker)
    assert (look["kind"], look["name"], look["code"], look["champion"], look["mood"]) == ("player", "Faker", "T1", "Azir", "azir")
    assert "/art/champions/Azir.jpg" in look["painting"] and "/art/champions/Azir-small.webp" in look["painting_small"]
    assert "/art/players/faker.webp" in look["photo"] and look["head_vars"].startswith("--a:")
    assert look["stand_in"] is False and look["face_vars"].startswith("--fx:")


def test_someone_who_has_not_played_gets_a_painting_for_their_role(on_a_page, art_folder):
    put(art_folder, "champions/Ahri.jpg")
    faker = player_item("Faker")
    plays(faker, "")
    look = cards.card_look(faker)
    assert (look["champion"], look["stand_in"], look["mood"]) == ("Ahri", True, "ahri")
    assert look["painting_small"] == look["painting"]                     # there is no small copy


def test_without_any_picture_the_page_still_has_his_champions_colours(on_a_page, art_folder):
    faker = player_item("Faker")
    plays(faker, "Jhin")
    look = cards.card_look(faker)
    assert (look["painting"], look["photo"], look["mood"], look["initials"]) == ("", "", "jhin", "F")
    assert look["team_vars"].startswith("--team:#")


def test_a_pro_team_borrows_the_painting_of_its_best_player(on_a_page, art_folder):
    put(art_folder, "champions/Jhin.jpg", "champions/Vi.jpg", "teams/gen.webp")
    plays(player_item("Ruler"), "Jhin")
    plays(player_item("Chovy"), "Vi")
    team = team_item("GEN")
    look = cards.card_look(team, lead=player_item("Ruler"))
    assert (look["kind"], look["name"], look["champion"], look["photo"]) == ("team", "Gen.G", "Jhin", "")
    assert "/art/teams/gen.webp" in look["logo"] and look["logo_on"] == "dark"
    put(art_folder, "teams/gen-badge.webp")
    del g.pictures                                                        # the next page looks into the folder again
    look = cards.card_look(team, lead=player_item("Chovy"))
    assert "/art/teams/gen-badge.webp" in look["logo"] and look["logo_on"] == "light" and look["champion"] == "Vi"


def test_an_unknown_player_is_no_crash(on_a_page, art_folder):
    assert cards.card_look(("player", 999999))["name"] == "Unknown"
    assert cards.card_look(("team", 999999))["mood"] == cards.USUAL_MOOD


def test_photos_and_logos_are_for_people_who_are_signed_in(season_app, art_folder):
    put(art_folder, "champions/Jhin.jpg", "players/ruler.webp", "teams/gen.webp", "teams/gen-badge.webp")
    with season_app.test_request_context("/login"):
        g.user = None
        for item in [player_item("Ruler"), team_item("GEN")]:
            look = cards.card_look(item)
            assert look["photo"] == "" and look["logo"] == ""


@pytest.mark.parametrize("name", ["T1", "Faker", "Wunderkind Longname", "ShowMaker", "Ä", "Il", "WWWWWWWWWWWW"])
def test_every_name_fits_on_its_card(name):
    sizes = dict(pair.split(":") for pair in cards.name_vars(name).split(";"))
    for kind, share, size in (("name", 86, 15.5), ("thin", 88, 21.5)):
        cut, shrink = float(sizes[f"--{kind}-cut"].rstrip("%")), float(sizes[f"--{kind}-fit"])
        narrow, normal, wide = (cards._width(name, column) for column in range(3))
        width = normal + (wide - normal) * (cut - 100) / 25 if cut >= 100 else narrow + (normal - narrow) * (cut - 75) / 25
        assert width * shrink * size <= share + .5
        assert 75 <= cut <= 112 and 0 < shrink <= 1


def test_initials():
    assert [cards.initials(name) for name in ("Faker", "ShowMaker", "Hans Sama", "deokdam", "T1")] == ["F", "SM", "HS", "D", "T1"]


@pytest.mark.parametrize("last, games, form", [
    ([20, 20, 23, 23, 23], 9, "up"), ([20, 20, 22, 23, 23], 9, "steady"), ([20, 20, 17, 17, 17], 9, "down"),
    ([30, 30, 30], 3, "steady"),                                          # too few games to say anything
])
def test_in_form_is_fifteen_per_cent_better_in_the_last_three(last, games, form):
    assert cards.form_of({"last": last, "average": 20, "games": games}) == form


def test_no_average_is_no_form():
    assert cards.form_of({"last": [], "average": 0, "games": 0}) == "steady"
    assert cards.form_of({"last": [1] * 5, "average": None, "games": 5}) == "steady"


# ── The colours ──────────────────────────────────────────────────────────────

def light(colour):
    """How bright a colour is, as the accessibility rules count it. Written here again, so that a mistake in
    champion_moods.py cannot hide itself."""
    parts = [int(colour[at:at + 2], 16) / 255 for at in (1, 3, 5)]
    parts = [part / 12.92 if part <= .04045 else ((part + .055) / 1.055) ** 2.4 for part in parts]
    return .2126 * parts[0] + .7152 * parts[1] + .0722 * parts[2]


def contrast(one, other):
    darker, lighter = sorted((light(one), light(other)))
    return (lighter + .05) / (darker + .05)


WORDS_ON = [(words, ground) for words in ("pen", "pen2", "mt", "up", "dn") for ground in ("ground", "sunk", "panel")]
WORDS_ON += [(words, card) for words in ("sink", "sink2", "ms") for card in ("stock", "stock2")]
WORDS_ON += [("on", "metal"), ("on", "glow")]


@pytest.mark.parametrize("name", sorted(cards.MOODS))
def test_everything_can_be_read_on_every_mood(name):
    colours = cards.MOODS[name]
    weak = {f"{words} on {ground}": round(contrast(colours[words], colours[ground]), 2)
            for words, ground in WORDS_ON if contrast(colours[words], colours[ground]) < 4.5}
    assert weak == {}


def test_a_light_page_has_dark_words():
    for name, colours in cards.MOODS.items():
        assert colours["day"] == (light(colours["ground"]) > light(colours["pen"])), name


def test_the_data_file_holds_colours_and_nothing_else():
    keys = None
    for name, colours in cards.MOODS.items():
        keys = keys or set(colours)
        assert set(colours) == keys and colours["day"] in (True, False), name
        assert all(re.fullmatch("#[0-9a-f]{6}", value) for key, value in colours.items() if key != "day"), name


def test_every_champion_of_the_picture_data_has_a_mood():
    assert [name for name in pictures.FACES if name not in cards.MOODS] == []
    assert cards.USUAL_MOOD in cards.MOODS


def painting_file(path, colour=(60, 90, 200)):
    """A made-up painting: one colour, with a bright yellow patch."""
    image = pytest.importorskip("PIL.Image")
    path.parent.mkdir(parents=True, exist_ok=True)
    picture = image.new("RGB", (240, 141), colour)
    picture.paste((250, 215, 90), (140, 20, 200, 80))
    picture.save(path)


@pytest.mark.parametrize("colour", [(60, 90, 200), (120, 20, 30), (0, 0, 0), (255, 255, 255), (30, 160, 60), (128, 128, 128)])
def test_colours_worked_out_from_any_painting_can_be_read(tmp_path, colour):
    painting_file(tmp_path / "champions" / "Newcomer.png", colour)
    for name in ("Newcomer", "Azir", "Vi"):                               # a dark page, a light one, and a calm one
        colours = champion_moods.mood_of(tmp_path / "champions" / "Newcomer.png", name)
        assert colours["day"] == (name == "Azir")
        assert min(contrast(colours[words], colours[ground]) for words, ground in WORDS_ON) >= 4.5


def test_a_new_champion_gets_colours_in_the_art_folder(on_a_page, art_folder):
    painting_file(art_folder / "champions" / "Newcomer.jpg")
    painting_file(art_folder / "champions" / "Jhin.jpg")                  # known, so it is left alone
    (art_folder / "champions" / "Broken.jpg").write_bytes(JPG)
    assert champion_moods.add_new(art_folder) == ["Newcomer"]
    assert list(champion_moods.read_moods(art_folder / "moods.json")) == ["Newcomer"]
    assert champion_moods.add_new(art_folder) == []                       # not twice

    faker = player_item("Faker")
    plays(faker, "Newcomer")
    look = cards.card_look(faker)
    assert look["mood"] == "newcomer"
    assert cards.mood("newcomer")["vars"] != cards.mood(cards.USUAL_MOOD)["vars"]


def test_fetching_a_new_champion_works_out_its_colours(art_folder, monkeypatch, capsys):
    def fake_fetch(names, folder, again):
        painting_file(Path(folder) / "Newcomer.jpg")
        return 1, []

    monkeypatch.setattr(fetch_champions, "fetch", fake_fetch)
    monkeypatch.setattr("sys.argv", ["fetch_champions.py", "Newcomer"])
    with pytest.raises(SystemExit) as end:
        fetch_champions.main()
    assert end.value.code == 0 and "New colours for Newcomer." in capsys.readouterr().out
    assert (art_folder / "moods.json").exists()


@pytest.mark.parametrize("user_id", EVERYBODY)
def test_the_colours_are_a_file_for_everybody(season_app, user_id):
    client = season_app.test_client()
    if user_id:
        sign_in(client, user_id)
    answer = client.get("/mood/jhin.css")
    assert answer.status_code == 200 and answer.mimetype == "text/css"
    assert f"--ground:{cards.MOODS['jhin']['ground']}" in answer.text
    assert "max-age=86400" in answer.headers["Cache-Control"]


def test_an_unknown_champion_gets_the_usual_colours(season_app):
    client = season_app.test_client()
    usual = client.get(f"/mood/{cards.USUAL_MOOD}.css").text
    for name in ("nobody", "x%7D%20body%7Bdisplay:none"):
        assert client.get(f"/mood/{name}.css").text == usual


# ── A page that is a painting ────────────────────────────────────────────────

PAINTED = """{% extends "base.html" %}{% set painted = card_look(item, lead=lead) %}
{% block title %}Painted{% endblock %}{% block body_class %}player-page{% endblock %}
{% block content %}<h1 class="sr">{{ painted.name }}</h1>{% endblock %}"""


@pytest.mark.parametrize("league_id, user_id", [
    (league_id, user_id) for league_id, people in ((1, (2, 3, 90)), (2, (2, 3, 90)), (3, (92,))) for user_id in people])
@pytest.mark.parametrize("champion, day", [("Azir", True), ("Jhin", False)])
def test_a_painted_page(season_app, art_folder, league_id, user_id, champion, day):
    """A finished, a running and an empty league, as commissioner, manager and member."""
    put(art_folder, f"champions/{champion}.jpg", "players/ruler.webp")
    with season_app.test_request_context(f"/l/{league_id}/"):
        g.user, g.league = users.get(user_id), db.one("SELECT * FROM leagues WHERE id = ?", (league_id,))
        ruler = player_item("Ruler")
        g.looks = {ruler: {"name": "Ruler", "pro_team": "GEN", "champion": champion, "role": "ADC", "shares_name": False}}
        page = render_template_string(PAINTED, item=ruler, lead=None)
    body = re.search('<body class="([^"]*)"', page)[1].split()
    assert "wears" in body and "player-page" in body and ("day" in body) == day
    assert f"/mood/{champion.lower()}.css" in page and "css/scene.css" in page and "js/card.js" in page
    assert f'<meta name="theme-color" content="{cards.MOODS[champion.lower()]["sunk"]}">' in page
    assert page.count('class="giant"') == 1 and "/art/players/ruler.webp" in page
    assert "style=" not in page and "<style" not in page


def test_other_pages_are_not_painted(season_app):
    client = season_app.test_client()
    for user_id in (2, 3, 90):
        sign_in(client, user_id)
        page = client.get("/l/2/").get_data(as_text=True)
        assert "scene.css" not in page and "card.js" not in page and "/mood/" not in page and 'id="paint"' not in page


# ── The browser draws the same ───────────────────────────────────────────────

RUN_CARD_JS = """
const fs = require("fs");
const list = {toggle: function () {}, contains: function () { return false; }};
global.window = {Rifty: {}};
global.document = {body: {classList: list}};
eval(fs.readFileSync(process.argv[1], "utf8"));
const calls = JSON.parse(fs.readFileSync(0, "utf8"));
console.log(JSON.stringify(calls.map(function (call) { return window.Rifty[call[0]](...call.slice(1)); })));
"""


def draw_in_the_browser(calls):
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    result = subprocess.run(["node", "-e", RUN_CARD_JS, str(ROOT / "static/js/card.js")], input=json.dumps(calls),
                            capture_output=True, text=True, timeout=30, check=True)
    return json.loads(result.stdout)


def every_kind_of_look(folder):
    """One look for each thing that can be there or missing."""
    put(folder, "champions/Jhin.jpg", "champions/Jhin-small.webp", "champions/Ahri.jpg", "players/ruler.webp",
        "players/zeus.webp", "teams/gen-badge.webp", "teams/t1.webp")
    ruler, chovy, faker, zeus, kiin = (player_item(name) for name in ("Ruler", "Chovy", "Faker", "Zeus", "Kiin"))
    for item, champion in ((ruler, "Jhin"), (chovy, "Jhin"), (faker, ""), (zeus, "Vi"), (kiin, "Vi")):
        plays(item, champion)
    pictures.looks()[zeus]["role"] = pictures.looks()[kiin]["role"] = "Top"
    looks = [cards.card_look(item) for item in (ruler, chovy, faker, zeus, kiin)]
    looks += [cards.card_look(team_item(name), lead=ruler) for name in ("GEN", "T1", "KT")]
    looks += [cards.champion_look("Jhin"), looks[4] | {"name": """<b>"Mc'Name" & co</b>""", "initials": "<&"}]
    return looks


def test_the_kinds_of_look_are_all_different(on_a_page, art_folder):
    looks = every_kind_of_look(art_folder)
    assert [(bool(look["painting"]), bool(look["photo"]), look["stand_in"]) for look in looks[:5]] == [
        (True, True, False), (True, False, False), (True, False, True), (False, True, False), (False, False, False)]
    assert [(bool(look["logo"]), look["logo_on"]) for look in looks[5:8]] == [(True, "light"), (True, "dark"), (False, "light")]


def test_card_js_draws_what_the_macros_draw(on_a_page, art_folder):
    def macro(name):
        return get_template_attribute("_shared/cards.html", name)

    bars = form_bars([20, 30, 25], 24)
    full = {"number": "119.1", "say": " projected", "bars": bars, "role": "Mid", "note": "Wed v <KT> & \"HLE\"", "in_form": True}
    calls, expected = [], []
    for look in every_kind_of_look(art_folder):
        calls += [("windowHtml", look), ("miniHtml", look), ("miniHtml", look, {"width": 44, "head": True}),
                  ("paintingHtml", look), ("paintingHtml", look, False)]
        expected += [macro("window")(look), macro("mini")(look), macro("mini")(look, width=44, head=True),
                     macro("painting")(look), macro("painting")(look, False)]
        for options in ({}, full, {"note": "Pick 12", "thin": True}):
            calls.append(("cardHtml", look, options))
            expected.append(macro("card")(look, **options))
    drawn = draw_in_the_browser(calls)
    for call, browser, server in zip(calls, drawn, expected, strict=True):
        assert browser == str(server).strip(), call[0]
    assert "<b>\"Mc" not in "".join(drawn)                               # a name never becomes a part of the page


def test_the_css_knows_every_class_of_the_card():
    css = "".join((ROOT / "static/css" / name).read_text() for name in ("base.css", "pieces.css", "card.css", "scene.css"))
    markup = (ROOT / "static/js/card.js").read_text()
    classes = {name for group in re.findall(r'class="([a-z -]+)', markup) for name in group.split() if not name.endswith("-")}
    assert len(classes) > 15
    assert [name for name in sorted(classes) if f".{name}" not in css] == []


# ── With real numbers ────────────────────────────────────────────────────────

def test_a_card_with_the_numbers_of_the_running_season(on_a_page, art_folder):
    item = player_item("Faker")
    facts = projections.details(2, [item], "2027-05-14")[item]
    page = render_template_string(
        """{% import "_shared/cards.html" as cards with context %}
           {{ cards.card(look, facts.points|pts, " projected", form_bars(facts.last, facts.average), in_form=form_of(facts) == "up") }}""",
        look=cards.card_look(item), facts=facts)
    assert "Faker" in page and 'class="card-num"' in page and "<svg" in page


# ── The badge of a pro team ──────────────────────────────────────────────────

def test_a_zip_may_bring_badges(season, art_folder, tmp_path):
    saved, refused = picture_files.import_zip(make_zip(tmp_path, {"teams/GEN-badge.png": PNG, "teams/xx-badge.png": PNG}), str(art_folder))
    assert saved == ["teams/gen-badge.png"] and len(refused) == 1
    assert files_in(art_folder) == ["teams/gen-badge.png"]
