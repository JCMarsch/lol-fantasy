"""Nothing may lie over a name, and nothing may shrink. Measured in a real browser, on a phone, a tablet and a laptop."""

import json

import pytest

from database import connection as db
from tests.browser.test_looks import ALEX, season_site          # noqa: F401 (a fixture)
from tests.test_crests import RECIPE

SCREENS = [(360, 740), (390, 844), (768, 1024), (1024, 768), (1366, 768)]
BOX = """const box = where => { const words = document.createRange(), it = document.querySelector(where);
    words.selectNodeContents(it); return (it.matches('svg, .crest, .big-badge') ? it : words).getBoundingClientRect(); };"""


def look(enter, site, path, width, height):
    page = enter(site, ALEX, name=f"at{width}", path=path, phone=width < 700, width=width, height=height)
    page.run("document.fonts.ready.then(() => true)")
    return page


@pytest.mark.parametrize("width, height", SCREENS)
def test_the_crest_begins_where_the_name_ends(season_site, enter, width, height):          # noqa: F811
    site = season_site("make_season")
    db.query("UPDATE fantasy_teams SET name = 'Boss team' WHERE league_id = 2 AND id = 200")      # short, so the letters are big
    page = look(enter, site, "/your-team/crest", width, height)
    # The box of the letters has some air below them, so a few pixels do not count
    over = page.run(f"(() => {{ {BOX} const name = box('.cname'); return name.top + name.height * .86 - box('.cbig .crest').top; }})()")
    assert over <= 4


@pytest.mark.parametrize("width, height", SCREENS)
def test_the_badge_leaves_the_name_of_a_pro_team_alone(season_site, enter, width, height):          # noqa: F811
    page = look(enter, season_site("make_season"), "/pro-teams/4", width, height)
    apart = page.run(f"""(() => {{ {BOX} const badge = document.querySelector('.big-badge').getBoundingClientRect(), name = box('.giant');
        return badge.left >= name.right - 8 || badge.top >= name.top + name.height * .8; }})()""")
    assert apart


@pytest.mark.parametrize("path", ["/players/31", "/pro-teams/4", "/team", "/table"])
def test_my_crest_at_the_top_is_the_same_size_everywhere(season_site, enter, path):          # noqa: F811
    """On the page of a player it was half as wide, because "own" was the name of two different things."""
    site = season_site("make_season")
    db.query("INSERT INTO team_crests (league_id, fantasy_team_id, recipe) VALUES (2, 200, ?)", (json.dumps(RECIPE),))
    page = look(enter, site, path, 1366, 768)
    assert page.run("document.querySelector('.top a[href=\"/me\"] .crest').getBoundingClientRect().width") == 26


def test_the_opponent_stays_on_one_line(season_site, enter):          # noqa: F811
    page = look(enter, season_site("make_season"), "/players/31", 768, 1024)
    assert page.run("Math.max(...[...document.querySelectorAll('.plain-l b')].map(one => { const words = document.createRange(); words.selectNodeContents(one); return words.getBoundingClientRect().height; }))") < 30


@pytest.mark.parametrize("width, height", SCREENS)
def test_the_swap_button_covers_no_words(season_site, enter, width, height):          # noqa: F811
    """With seven cards four stand in a row on a phone, and that leaves little room. No matches are known here."""
    site = season_site("make_season")
    db.query("DELETE FROM pro_series WHERE match_date >= '2027-05-17'")
    page = look(enter, site, "/team", width, height)
    page.run("document.querySelector('.hand').classList.add('seven')")
    page.run("document.querySelector('.hand').append(document.querySelector('.hand li:nth-child(4)').cloneNode(true))")
    page.wait_for("document.getAnimations().length === 0")
    assert "You're set for" in page.sees()
    under = page.run("""[...document.querySelectorAll('.hand li')].filter(card => {
        const button = card.querySelector('.swapb i').getBoundingClientRect(), words = document.createRange();
        words.selectNodeContents(card.querySelector('.card-note > span'));
        const place = words.getBoundingClientRect();
        return place.width === 0 || (place.right > button.left && place.bottom > button.top && place.top < button.bottom); }).length""")
    assert under == 0
