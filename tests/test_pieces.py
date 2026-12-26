"""The shared pieces of a page: templates/_shared/bands.html, forms.html and ui.html, and the numbers behind them."""

import re
from pathlib import Path

import pytest
from flask import g, render_template_string

import helpers
from database import connection as db
from database import users
from tests.test_cards import contrast
from tests.test_guard import template_mistakes

PROJECT = Path(__file__).resolve().parent.parent
IMPORTS = """{% import "_shared/ui.html" as ui with context %}{% import "_shared/bands.html" as bands with context %}
             {% import "_shared/forms.html" as forms with context %}"""


@pytest.fixture
def show(season_app):
    """show("{{ ui.empty('Nothing') }}", x=1) gives the HTML of it, as Alex sees it in league 2."""
    with season_app.test_request_context("/l/2/"):
        g.user, g.league = users.get(2), db.one("SELECT * FROM leagues WHERE id = 2")
        yield lambda template, **values: re.sub(r"\s+", " ", render_template_string(IMPORTS + template, **values))


BLUE, RED = ("cobalt", "tally"), ("clay", "keep")


def side(kit, name, points, **more):
    return {"kit": kit, "name": name, "points": points, **more}


# ── Numbers ──────────────────────────────────────────────────────────────────

def test_the_line_leans_over_whoever_is_behind():
    assert helpers.lean(130, 100) == 10 and helpers.lean(100, 130) == -10
    assert helpers.lean(500, 100) == 15 and helpers.lean(100, 100) == 0
    assert helpers.lean(None, 100) == 0 and helpers.lean(100, None) == 0
    assert helpers.push(20) == 4 and helpers.push(-100) == -6 and helpers.push(None) == 0


def test_numbers_in_words():
    assert helpers.pts(81.25) in ("81.2", "81.3") and helpers.pts(0) == "0.0" and helpers.pts(None) == ""
    assert helpers.pts(-4) == "\u22124.0" and helpers.signed(12.34) == "+12.3" and helpers.signed(0.0) == "0.0"
    assert helpers.pts(-0.01) == "0.0"                       # never "minus nothing"
    assert [helpers.ordinal(number) for number in (1, 2, 3, 4, 11, 12, 13, 21, 112)] == \
        ["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "112th"]
    assert helpers.role_name("ADC") == "Bot" and helpers.role_name("Mid") == "Mid"


def test_form_bars(app):
    bars = helpers.form_bars([10, 20, 30], 20)
    assert bars.count('class="d"') == 1 and bars.count('class="u"') == 2
    assert "Last 3 games: 10.0, 20.0, 30.0. Average 20.0" in bars
    assert helpers.form_bars([], 20) == "" and helpers.form_bars([1], 0) == "" and helpers.form_bars([1], None) == ""


def test_words_can_be_read_on_the_ground_of_every_team():
    css = (PROJECT / "static/css/ground.css").read_text(encoding="utf-8")
    words = dict(re.findall(r"--(pen2?|mt): (#[0-9a-f]{6})", css))
    grounds = {(kit, name): colour for kit, line in re.findall(r"\.kit-(\w+) +\{([^}]+)\}", css)
               for name, colour in re.findall(r"--(kg|ks|kp): (#[0-9a-f]{6})", line)}
    assert len(words) == 3 and len(grounds) == 3 * len(helpers.COLOURS)
    assert not [(word, where) for word in words for where in grounds if contrast(words[word], grounds[where]) < 4.5]
    # the strip that a phone draws above the page is the same ground
    assert helpers.GROUNDS == {kit: grounds[kit, "kg"] for kit in helpers.COLOURS}


def test_a_crest_keeps_all_its_parts():
    """Rules that take the fill away from the paths of a crest leave nothing of one that its team has made itself."""
    for sheet in (PROJECT / "static/css").glob("*.css"):
        assert not re.findall(r"\.crest *> *path *\{[^}]*(?:fill|stroke): *none", sheet.read_text(encoding="utf-8")), sheet.name


# ── Bands ────────────────────────────────────────────────────────────────────

def test_a_pair_shows_who_is_ahead_without_colour_alone(show):
    page = show('{{ bands.pair(a, b, "Mid") }}', a=side(BLUE, "Calix", 92.3, say="173.0 proj"), b=side(RED, "Faker", 75.2))
    assert 'class="hf a hi kit-cobalt"' in page and 'class="hf b lo kit-clay"' in page
    assert "Calix ahead by" in page and "+17.1" in page and "--p:3.42" in page and "173.0 proj" in page


def test_a_pair_with_an_empty_place_and_one_that_is_level(show):
    page = show('{{ bands.pair(a, b, "Top", href="/x") }}', a=side(BLUE, None, None), b=side(RED, "Zeus", 56.6))
    assert "Nobody" in page and 'href="/x"' in page and 'class="hf b hi' in page
    page = show('{{ bands.pair(a, b, "Top") }}', a=side(BLUE, "Doran", 5), b=side(RED, "Zeus", 5))
    assert "ahead by" not in page and page.count(" hi ") == 2


def test_a_pair_can_go_by_another_number(show):
    left, right = side(BLUE, "Doran", None, projected=30), side(RED, "Zeus", None, projected=10)
    assert "+20.0" in show('{{ bands.pair(a, b, "Top", number="projected") }}', a=left, b=right)


def test_fixtures_played_and_to_come(show):
    played = show("{{ bands.fixture(a, b, href='/m', mine=True) }}", a=side(BLUE, "Accountants", 339.8, manager="Alex"),
                  b=side(RED, "Fakers", 366.9))
    assert 'class="fs a lo kit-cobalt"' in played and "366.9" in played and 'class="mine"' in played and "Alex" in played
    to_come = show("{{ bands.fixture(a, b) }}", a=side(BLUE, "Accountants", None), b={"name": "The winner of match 1"})
    assert "<strong>" not in to_come and "The winner of match 1" in to_come and " lo " not in to_come
    assert "seed 2" in show("{{ bands.fixture(a, b) }}", a={"name": "seed 1"}, b={"name": "seed 2"})


def test_pro_matches(show):
    page = show("{% call bands.pro_match(a, b) %}Yours: Faker{% endcall %}",
                a={"short": "T1", "name": "T1", "wins": 2}, b={"short": "GEN", "name": "Gen.G", "wins": 0})
    assert 'class="ps hi"' in page and 'class="ps b lo"' in page and "Yours: Faker" in page
    page = show("{{ bands.pro_match(a, b, '09:00') }}", a={"short": "T1", "name": "T1", "wins": None},
                b={"short": "NEW", "name": "Somebody new", "wins": None})
    assert "09:00" in page and "Somebody new" in page


def test_news_and_results(show):
    page = show("{% call bands.move(kit, 'Mon 3 May') %}{{ name }} added Clozer{% endcall %}", kit=BLUE, name="<b>Alex")
    assert "kit-cobalt" in page and "&lt;b&gt;Alex added Clozer" in page
    assert 'aria-label="won, lost"' in show('{{ bands.results(["W", "L"]) }}')


# ── Lists and empty places ───────────────────────────────────────────────────

def test_rows_states_and_empty_lists(show):
    assert 'class="pic' in show("{{ ui.who(('team', 1), 'T1', 'Pro team', '/p') }}")
    assert "class=\"pic" not in show("{{ ui.who(None, 'Alex') }}")
    assert 'class="diff up">+3.0' in show("{{ ui.diff(3) }}")
    assert 'class="diff"' in show("{{ ui.diff(-3) }}") and "down" in show("{{ ui.diff(-3, loss=True) }}")
    assert "None yet" in show("{{ ui.empty('None yet', 'They come later.') }}")
    for word in ("open", "upcoming", "locked", "in play", "provisional", "final"):
        assert word.capitalize() in show("{{ ui.week_state(word) }}", word=word)


# ── Forms ────────────────────────────────────────────────────────────────────

def test_form_rows(show):
    page = show('{{ forms.stepper("kill", "Kill", 3, 0, 10, step=0.5, error="Between 0 and 10.") }}')
    assert 'data-step="-0.5"' in page and 'aria-describedby="err-kill"' in page and "Between 0 and 10." in page
    page = show('{{ forms.select("adds", "Adds", [(0, "No limit"), (2, "2 a week")], 2) }}')
    assert '<option value="2" selected>' in page and '<option value="0">' in page
    assert " checked" in show('{{ forms.toggle("flex", "Flex slot", True) }}')
    assert " checked" not in show('{{ forms.toggle("flex", "Flex slot", False) }}')
    page = show('{{ forms.choice("late", "Late data", [("wait", "Wait", "Best"), ("go", "Go on", "")], "go") }}')
    assert page.count(" checked") == 1 and 'value="go" checked' in page
    page = show('{% call forms.more("Playoffs", "4 teams") %}inside{% endcall %}{% call forms.save_bar("Not saved") %}<b>x</b>{% endcall %}')
    assert "4 teams" in page and "inside" in page and "Not saved" in page
    assert 'aria-current="page">Past' in show('{{ forms.views([("a", "Next", "/a"), ("b", "Past", "/b")], "b", "Weeks") }}')


# ── The CSS ──────────────────────────────────────────────────────────────────

def test_every_class_of_the_shared_pieces_has_its_css():
    css = "".join((PROJECT / "static" / "css" / name).read_text(encoding="utf-8") for name in ("base.css", "pieces.css"))
    known = set(re.findall(r"\.([a-z][\w-]*)", css))
    used = set()
    for name in ("bands.html", "forms.html"):
        source = (PROJECT / "templates" / "_shared" / name).read_text(encoding="utf-8")
        assert template_mistakes(source) == []
        for classes in re.findall(r'class="([^"]*)"', source):
            used |= set(re.sub(r"\{\{.*?\}\}|\{%.*?%\}|kit-", " ", classes).split())
    assert used - known - {"a", "b", "t"} == set()
