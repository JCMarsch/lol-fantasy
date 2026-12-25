"""The guards around every page: the league door, permissions, forms, and reading the code for mistakes.

These tests look at whatever pages exist, so a new package is checked without adding anything here.
"""

import ast
import re
from pathlib import Path

import pytest
from flask import abort, g, jsonify, url_for

import helpers
from blueprints._league import (
    also_when_finished, commissioner_required, league_blueprint, manager_required, member_required,
    site_admin_required,
)
from database import connection as db
from tests import website
from tests.helpers import league_tables, unsafe_sql
from tests.website import COMMISSIONER, MANAGER, NEW_COMMISSIONER, SITE_ADMIN, WATCHER, sign_in

PROJECT = Path(__file__).resolve().parent.parent


# ── A small league of pages, some right and some wrong ───────────────────────
# So that the checks below are tested too, however few real pages there are.

def add_sample_pages(app):
    bp = league_blueprint("sample", __name__)

    @bp.get("/sample/teams")
    def teams():
        return jsonify([team["name"] for team in g.teams])

    @bp.get("/sample/trades/<int:trade_id>")
    def trade(trade_id):
        row = db.one("SELECT * FROM trades WHERE league_id = ? AND id = ?", (g.league["id"], trade_id))
        return jsonify(dict(row)) if row else abort(404)

    @bp.get("/sample/me")
    def me():
        return jsonify(league=g.league["id"], user=g.user["id"], team=g.team["id"] if g.team else None,
                       role=g.member["role"], link=url_for("sample.teams"),
                       other_link=url_for("sample.teams", league_id=7), kit=helpers.my_kit())

    @bp.post("/sample/any-member")
    @member_required
    def any_member():
        return "ok"

    @bp.post("/sample/move")
    @manager_required
    def move():
        return "ok"

    @bp.post("/sample/rules")
    @commissioner_required
    def rules():
        return "ok"

    @bp.post("/sample/invite")
    @also_when_finished
    @commissioner_required
    def invite():
        return "ok"

    app.register_blueprint(bp)
    app.add_url_rule("/sample-site", "sample_site", site_admin_required(lambda: "ok"))
    return app


@pytest.fixture
def sample(app):
    return add_sample_pages(app).test_client()


# ── The door ─────────────────────────────────────────────────────────────────

def test_the_door_hands_over_league_team_and_person(sample):
    sign_in(sample, MANAGER)
    assert sample.get("/l/2/sample/me").json == {
        "league": 2, "user": 3, "team": 201, "role": "manager", "kit": ["clay", "halves"],
        "link": "/l/2/sample/teams", "other_link": "/l/7/sample/teams"}
    assert sample.get("/l/2/sample/teams").json == ["Secret2-0", "Secret2-1"]
    sign_in(sample, WATCHER)
    assert sample.get("/l/2/sample/me").json["team"] is None


def test_the_site_admin_is_a_stranger_in_a_league(sample):
    sign_in(sample, SITE_ADMIN)
    assert sample.get("/l/2/sample/teams").status_code == 404
    assert sample.get("/sample-site").status_code == 200
    sign_in(sample, COMMISSIONER)
    assert sample.get("/sample-site").status_code == 404


def test_another_leagues_trade_is_not_found(sample):
    sign_in(sample, COMMISSIONER)
    assert sample.get("/l/2/sample/trades/2000").status_code == 200
    assert sample.get("/l/2/sample/trades/3000").status_code == 404


@pytest.mark.parametrize("number", ["9223372036854775808", "9" * 30, "9" * 5000])
def test_a_number_too_long_for_the_database_is_not_found(sample, number):
    sign_in(sample, COMMISSIONER)
    assert sample.get(f"/l/{number}/sample/teams").status_code == 404
    assert sample.get(f"/l/2/sample/trades/{number}").status_code == 404
    assert sample.get(f"/l/2/sample/trades/{'9' * 18}").status_code == 404


@pytest.mark.parametrize("user, any_member, move, rules", [
    (COMMISSIONER, 200, 200, 200), (MANAGER, 200, 200, 403), (WATCHER, 200, 403, 403), (SITE_ADMIN, 404, 404, 404)])
def test_who_may_send_which_form(sample, user, any_member, move, rules):
    sign_in(sample, user)
    answers = [sample.post(f"/l/2/sample/{form}").status_code for form in ("any-member", "move", "rules")]
    assert answers == [any_member, move, rules]


def test_a_removed_member_is_out_at_the_next_click(sample):
    sign_in(sample, MANAGER)
    assert sample.get("/l/2/sample/teams").status_code == 200
    db.query("DELETE FROM league_members WHERE league_id = 2 AND user_id = ?", (MANAGER,))
    assert sample.get("/l/2/sample/teams").status_code == 404


def test_a_lost_role_counts_at_the_next_click(sample):
    sign_in(sample, COMMISSIONER)
    assert sample.post("/l/2/sample/rules").status_code == 200
    db.query("UPDATE league_members SET role = 'manager' WHERE league_id = 2 AND user_id = ?", (COMMISSIONER,))
    assert sample.post("/l/2/sample/rules").status_code == 403


def test_a_finished_league_can_be_read_but_not_changed(sample):
    db.query("UPDATE league_members SET role = 'commissioner' WHERE league_id = 1 AND user_id = ?", (WATCHER,))
    sign_in(sample, WATCHER)
    assert sample.get("/l/1/sample/teams").status_code == 200
    assert sample.head("/l/1/sample/teams").status_code == 200
    assert sample.post("/l/1/sample/any-member").status_code == 409
    assert sample.post("/l/1/sample/invite").status_code == 200          # letting someone in to look at it


def test_a_script_gets_json_and_no_login_page(sample):
    ask = {"Accept": "application/json"}
    assert sample.get("/l/2/sample/teams", headers=ask).status_code == 401
    sign_in(sample, COMMISSIONER)
    missing = sample.get("/l/3/sample/teams", headers=ask)
    assert missing.status_code == 404 and set(missing.json) == {"error"}


# ── The crawl over every page ────────────────────────────────────────────────

@pytest.mark.parametrize("with_sample", [False, True])
def test_every_page_says_who_may_use_it(app, with_sample):
    if with_sample:
        add_sample_pages(app)
    assert website.undeclared(app) == []
    assert website.not_through_the_door(app) == []


@pytest.mark.parametrize("with_sample", [False, True])
def test_nobody_gets_into_another_league(app, with_sample):
    if with_sample:
        add_sample_pages(app)
    assert website.open_to_outsiders(app) == []


@pytest.mark.parametrize("league, user, items_of", [
    (2, COMMISSIONER, None), (2, MANAGER, None), (2, WATCHER, None),
    (2, COMMISSIONER, 3), (2, MANAGER, 3),                     # the numbers of league 3's things, tried in league 2
    (1, WATCHER, None), (4, NEW_COMMISSIONER, None)])          # a finished league and an empty one
def test_no_page_crashes_or_shows_another_league(app, league, user, items_of):
    add_sample_pages(app)
    assert website.leaks_and_crashes(app, league, user, items_of) == []


@pytest.mark.parametrize("user", [COMMISSIONER, MANAGER])
def test_no_form_changes_another_league(app, user):
    add_sample_pages(app)
    before = website.everything_in(3)
    assert website.leaks_and_crashes(app, 2, user, items_of=3, method="POST") == []
    assert website.everything_in(3) == before


def test_the_crawl_finds_mistakes(app):
    """Each of these is a mistake somebody could make. If a check stops noticing it, this fails."""
    bp = league_blueprint("bad", __name__)
    bp.add_url_rule("/bad/form", "form", lambda: "ok", methods=["POST"])
    bp.add_url_rule("/bad/other", "other", lambda: "ok", methods=["DELETE"])

    @bp.get("/bad/trade/<int:trade_id>")
    def forgot_the_league(trade_id):
        return db.one("SELECT note FROM trades WHERE id = ?", (trade_id,))["note"]

    @bp.get("/bad/crash")
    def crash():
        raise RuntimeError("broken page")

    app.register_blueprint(bp)
    app.add_url_rule("/l/<int:league_id>/bad/side-door", "side_door", lambda league_id: f"Secret{league_id}")
    app.add_url_rule("/bad/open", "open", lambda: "ok")
    app.config["PROPAGATE_EXCEPTIONS"] = False           # show the error page instead of raising in the test

    assert website.undeclared(app) == ["POST /l/<int:league_id>/bad/form", "DELETE /l/<int:league_id>/bad/other", "GET /bad/open"]
    assert website.not_through_the_door(app) == ["/l/<int:league_id>/bad/side-door"]
    assert any("side-door" in problem for problem in website.open_to_outsiders(app))
    found = website.leaks_and_crashes(app, 2, COMMISSIONER, items_of=3)
    assert len(found) == 2 and "bad/trade" in found[0] and "bad/crash" in found[1]


def test_the_tabs_lead_somewhere(app):
    """A tab whose page does not exist is hidden. But if its blueprint is there, the page was only named
    differently, and the tab would stay hidden for ever."""
    for key, label, endpoint in helpers.TABS + helpers.LEAGUE_PAGES:
        if endpoint.split(".")[0] in app.blueprints:
            assert endpoint in app.view_functions, f"The tab {label} needs a page function called {endpoint}"


# ── Reading the code ─────────────────────────────────────────────────────────

# Modules of the 2026 app that still use the old database. Each goes away with the package that replaces it.
# Nothing may be added.
OLD_MODULES = {
    "database/__init__.py", "database/_common.py", "database/_connection.py", "database/analysis.py",
    "database/matchups.py", "database/players.py", "database/pro_schedule.py", "database/rosters.py",
    "database/scores.py", "database/settings.py", "database/teams.py", "database/trades.py", "database/waivers.py",
    "integrations/fetcher.py", "integrations/lolesports_schedule.py", "integrations/notifications.py",
    "scheduler.py", "services/debrief.py", "services/draft.py", "services/legacy_matchups.py",
    "services/legacy_projections.py", "services/legacy_scoring.py", "services/legacy_trades.py",
    "services/queued_moves.py", "services/recap.py", "services/waivers.py",
}
OLD_DOOR = re.compile(r"^\s*(import database\b(?!\.)|from database import get_db|from \.?_connection|from \._common)", re.M)


def new_code():
    """[(name, source)] of every module of the new app."""
    files = [PROJECT / "app.py", PROJECT / "scheduler.py"]
    for folder in ("blueprints", "database", "services", "integrations"):
        files += sorted((PROJECT / folder).rglob("*.py"))
    code = []
    for path in files:
        name = path.relative_to(PROJECT).as_posix()
        source = path.read_text(encoding="utf-8") if path.exists() else ""
        if source and not (name in OLD_MODULES and (OLD_DOOR.search(source) or name == "database/_connection.py")):
            code.append((name, source))
    return code


def test_new_code_uses_the_new_database():
    offenders = [name for name, source in new_code() if OLD_DOOR.search(source)]
    assert offenders == [], "Write `from database import connection as db`"


def test_every_query_names_its_league(site):
    """See unsafe_sql() in tests/helpers.py. Work for all leagues says `-- all leagues` in the SQL."""
    tables = league_tables()
    found = {name: unsafe_sql(source, tables) for name, source in new_code()}
    assert {name: queries for name, queries in found.items() if queries} == {}


def test_pages_contain_no_sql():
    """It belongs in database/ (or in an engine in services/)."""
    sql = re.compile(r"\s*(SELECT .* FROM|INSERT INTO|UPDATE \w+ SET|DELETE FROM)\b", re.S)
    offenders = []
    for name, source in new_code():
        if name.startswith("blueprints/") or name == "app.py":
            texts = [node.value for node in ast.walk(ast.parse(source))
                     if isinstance(node, ast.Constant) and isinstance(node.value, str)]
            offenders += [f"{name}: {text[:60]}" for text in texts if sql.match(text)]
    assert [line for line in offenders if "SELECT COUNT(*) FROM site_settings" not in line] == []


def template_mistakes(text):
    """What the browser would refuse, or what would leave a form unprotected."""
    text = re.sub(r"\{#.*?#\}", "", text, flags=re.S)
    mistakes = []
    if re.search(r"<style\b", text, re.I) or re.search(r"<[^>]*\sstyle\s*=", text, re.I):
        mistakes.append("a style inside the page")
    if re.search(r"<[^>]*\son[a-z]+\s*=", text):
        mistakes.append("a script in an on... attribute")
    for tag in re.findall(r"<script\b[^>]*>", text):
        if "src=" not in tag and 'type="application/json"' not in tag:
            mistakes.append("a script inside the page")
    for form in re.findall(r"<form\b.*?</form>", text, re.S):
        if re.search(r'method\s*=\s*["\']?post', form, re.I) and "csrf" not in form:
            mistakes.append("a form without ui.csrf()")
    if re.search(r"\|\s*safe\b|autoescape", text):
        mistakes.append("|safe or autoescape, which let HTML from users through")
    return mistakes


def test_templates_hold_no_scripts_styles_or_open_forms():
    found = {}
    for path in (PROJECT / "templates").rglob("*.html"):
        mistakes = template_mistakes(path.read_text(encoding="utf-8"))
        if mistakes:
            found[path.relative_to(PROJECT).as_posix()] = mistakes
    assert found == {}


@pytest.mark.parametrize("bad", [
    '<p style="color:red">', "<style>p{}</style>", "<script>go()</script>", '<a href="#" onclick="go()">',
    '<form method="post"><button>Go</button></form>', "<form method='post'></form>", "{{ team.name|safe }}",
    "{% autoescape false %}{{ team.name }}"])
def test_mistakes_in_templates_are_found(bad):
    assert len(template_mistakes(bad)) == 1


def test_good_templates_pass():
    assert template_mistakes('<form method="post">{{ ui.csrf() }}</form><script src="/static/js/base.js"></script>'
                             '<script type="application/json" id="data">{}</script><p data-vars="--ln:3">') == []
