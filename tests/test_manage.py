"""The pages of blueprints/leagues.py and blueprints/manage.py, opened and filled in through the real website.
What they do to a league is tested in tests/test_leagues.py."""

import html
import re

import pytest

from database import connection as db
from database import leagues as store
from database import users
from services import draft, league_people, leagues, rules
from tests import website
from tests.season_2027 import EMPTY, FINISHED, NOW, RUNNING
from tests.website import COMMISSIONER, MANAGER, NEW_COMMISSIONER, SITE_ADMIN, STRANGER, WATCHER, everything_in, sign_in

FRIDAY = NOW["friday"]
PAGES = ["", "members", "members/{user}", "teams", "invites", "rules", "weeks", "rosters", "rosters/{team}", "date", "close", "next"]
FORMS = ["start", "back-to-setup", "members/{user}", "members/{user}/remove", "teams", "teams/add", "teams/{team}/delete", "invites/new",
         "rules", "weeks/refresh", "weeks/add", "weeks/test", "weeks/1/close", "rosters/{team}", "date", "close", "next"]
LEAGUES = [(RUNNING, COMMISSIONER), (FINISHED, COMMISSIONER), (EMPTY, NEW_COMMISSIONER)]


@pytest.fixture
def browser(season_app):
    return season_app.test_client()


def address(league_id, path, user_id=3):
    return f"/l/{league_id}/manage/" + path.format(user=user_id, team=league_id * 100)


def text_of(answer):
    """The page as somebody reads it, without the tags."""
    page = re.sub(r"<(script|style|svg|template)\b.*?</\1>", " ", answer.get_data(as_text=True), flags=re.S)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", page)).split())


def send(browser, path, **fields):
    """Fill in a form and look at the page it leads to: (status of the answer, the words on the page after it)."""
    answer = browser.post(path, data=fields)
    return answer.status_code, text_of(browser.get(answer.location) if answer.status_code == 302 else answer)


def rules_form(league_id=None, **changes):
    """The rules form as a browser sends it. rules_form(**{"scoring.kill": "4"})"""
    league_rules = rules.for_day(league_id, "9999-12-31") if league_id else rules.make()
    form = {"switches": []}
    for group, key, kind, *_ in rules.FIELDS:
        name, value = f"{group}.{key}", league_rules[group][key]
        if kind == "bool":
            form["switches"].append(name)
            if value:
                form[name] = "1"
        elif kind == "roster":
            form[name] = next((shape for shape, slots in rules.SHAPES.items() if slots == value), "as it is")
        elif name not in rules.NOT_YET:
            form[name] = str(value)
    return {**form, **changes}


# ── Who may see what ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("league_id, commissioner", LEAGUES)
def test_who_opens_what(browser, league_id, commissioner):
    db.query("UPDATE league_members SET role = 'manager' WHERE league_id IN (1, 2) AND user_id = 90")
    outsiders = [STRANGER, SITE_ADMIN] + ([COMMISSIONER] if league_id == EMPTY else [])
    for user_id in outsiders:
        sign_in(browser, user_id)
        for path in ["rules", "history"] + ["manage/" + path.format(user=3, team=200) for path in PAGES]:
            assert browser.get(f"/l/{league_id}/{path}").status_code == 404
        for path in FORMS:
            assert browser.post(address(league_id, path)).status_code == 404

    before = everything_in(league_id)
    for user_id in [] if league_id == EMPTY else [MANAGER, WATCHER]:
        sign_in(browser, user_id)
        assert browser.get(f"/l/{league_id}/rules").status_code == browser.get(f"/l/{league_id}/history").status_code == 200
        assert b"/manage/" not in browser.get(f"/l/{league_id}/rules").data
        for path in PAGES:
            assert browser.get(address(league_id, path)).status_code == 403, path
        for path in FORMS:
            assert browser.post(address(league_id, path)).status_code in (403, 409), path        # 409: nothing changes in a finished one
    assert everything_in(league_id) == before

    sign_in(browser, commissioner)
    for path in ["rules", "history"] + ["manage/" + path.format(user=commissioner, team=league_id * 100) for path in PAGES]:
        no_teams = league_id == EMPTY and path == "manage/rosters/300"
        assert browser.get(f"/l/{league_id}/{path}").status_code in ((404,) if no_teams else (200, 302)), path


@pytest.mark.parametrize("league_id, commissioner", LEAGUES)
def test_forms_with_nothing_in_them(browser, league_id, commissioner):
    """Nobody types these, but a broken page or a curious person sends them. There is a sentence, never a crash."""
    sign_in(browser, commissioner)
    for path in FORMS:
        for fields in ({}, {"champion": "x", "sure": "1", "team_id": "x", "competition_id": "-1", "teams": "x", "draft_day": "x", "out": "player:x",
                            "in": "player:999999999", "why": "x", "starts_on": "2027-13-01", "ends_on": "x", "manager-200": "x", "name-200": ""}):
            if path.endswith("/remove"):
                continue
            db.query("UPDATE league_members SET role = 'commissioner' WHERE league_id = ? AND user_id = ?", (league_id, commissioner))
            assert browser.post(address(league_id, path), data=fields).status_code < 500, (path, fields)


def test_a_league_without_rules_or_competition(client):
    """League 4 of the small site: the row is there, and nothing else."""
    sign_in(client, NEW_COMMISSIONER)
    for path in ["rules", "history"] + ["manage/" + path.format(user=92, team=400) for path in PAGES]:
        assert client.get(f"/l/4/{path}").status_code < 500, path
    for path in FORMS:
        assert client.post(address(4, path, 92)).status_code < 500, path


def test_every_form_carries_the_token(season_app, browser):
    sign_in(browser, COMMISSIONER)
    pages = ["/leagues/new"] + [address(RUNNING, path) for path in PAGES] + [address(FINISHED, "next"), address(FINISHED, "teams")]
    for path in pages:
        forms = re.findall(r"<form[^>]*method=\"post\".*?</form>", browser.get(path).get_data(as_text=True), flags=re.S)
        assert all('name="csrf_token"' in form for form in forms), path
    season_app.config["WTF_CSRF_ENABLED"] = True
    assert browser.post(address(RUNNING, "teams/add"), data={"team_name": "x"}).status_code == 400


def test_the_champion_at_the_top(browser, monkeypatch):
    """With pictures switched on: also when the player it belongs to has left the competition."""
    monkeypatch.setattr("pictures.show_art", lambda: True)
    sign_in(browser, COMMISSIONER)
    for _ in range(2):
        for path in ("rules", "history", "manage/"):
            assert browser.get(f"/l/{RUNNING}/{path}").status_code == 200
        db.query("DELETE FROM competition_players WHERE competition_id = 2 AND player_id IN (SELECT player_id FROM roster_spots WHERE league_id = 2)")


def test_no_page_has_a_dash_or_a_word_from_the_code(browser):
    for league_id, commissioner in LEAGUES:
        sign_in(browser, commissioner)
        for path in ["rules", "history"] + ["manage/" + path.format(user=commissioner, team=league_id * 100) for path in PAGES]:
            said = text_of(browser.get(f"/l/{league_id}/{path}"))
            assert not re.search("\u2014|None[,.]|weekly_run|per_series|h2h|\\bADC\\b", said), (league_id, path)


# ── Making a league ──────────────────────────────────────────────────────────

def test_making_a_league_from_the_form(browser):
    sign_in(browser, STRANGER)
    assert "LCK 2027 Rounds 1-2" in text_of(browser.get("/leagues/new"))
    form = rules_form(name="Nexus Nights", team_name="Smite Club", competition_id="2", teams="5", draft_day="2027-05-16", draft_time="19:00",
                      **{"scoring.kill": "4"})
    status, said = send(browser, "/leagues/new", **form)
    league = db.one("SELECT * FROM leagues WHERE name = 'Nexus Nights'")
    assert status == 302 and "Your league is ready" in said and users.membership(league["id"], STRANGER)["role"] == "commissioner"
    assert rules.for_day(league["id"], "2027-06-01")["scoring"]["kill"] == 4
    assert draft.real_draft(league["id"])["scheduled_at"] == "2027-05-16T18:00:00Z"
    assert f"/join/{store.open_invites(league['id'], FRIDAY)[0]['token']}" in browser.get(address(league["id"], "invites")).get_data(as_text=True)


def test_mistakes_in_the_form_keep_what_was_typed(browser):
    sign_in(browser, STRANGER)
    answer = browser.post("/leagues/new", data=rules_form(name="Nexus Nights", competition_id="2", teams="3", **{"scoring.kill": "7"}))
    page = answer.get_data(as_text=True)
    assert answer.status_code == 400 and "Nexus Nights" in page and re.search(r'name="scoring.kill"[^>]*value="7|value="7[^>]*name="scoring.kill"', page)
    assert "Only 3 teams" in html.unescape(page) and db.one("SELECT COUNT(*) FROM leagues")[0] == 3


def test_a_wrong_draft_date_makes_no_league(browser):
    """Better to say so than to make the league without a date."""
    sign_in(browser, STRANGER)
    status, said = send(browser, "/leagues/new", **rules_form(name="Nexus Nights", competition_id="2", teams="4", draft_day="2027-01-01"))
    assert status == 400 and db.one("SELECT COUNT(*) FROM leagues")[0] == 3


def test_a_form_with_rubbish_in_every_field(browser):
    sign_in(browser, STRANGER)
    for rubbish in ("", "x", "-1", "999999999999999999999", "NaN", "1e999", "\u0000"):
        form = {name: rubbish for name in [*rules_form(), "name", "team_name", "competition_id", "teams", "draft_day", "draft_time"]}
        assert browser.post("/leagues/new", data=form).status_code == 400, repr(rubbish)
    assert db.one("SELECT COUNT(*) FROM leagues")[0] == 3


# ── Joining ──────────────────────────────────────────────────────────────────

def test_joining_with_a_link(browser):
    token = league_people.invite_link(EMPTY, None, NEW_COMMISSIONER, FRIDAY)
    assert browser.get(f"/join/{token}").status_code == 302                                      # to the login page
    sign_in(browser, STRANGER)
    assert "New League" in text_of(browser.get(f"/join/{token}"))
    status, said = send(browser, f"/join/{token}", team_name="")
    assert status == 400 and users.membership(EMPTY, STRANGER) is None
    status, said = send(browser, f"/join/{token}", team_name="Smite Club")
    assert status == 302 and "You're in" in said
    assert browser.get(f"/join/{token}").status_code == 302                                      # in already
    assert browser.get("/join/no-such-link").status_code == 200 and browser.post("/join/no-such-link").status_code == 400


def test_the_link_of_a_running_league_does_not_name_it(client):
    sign_in(client, STRANGER)
    assert b"Secret2 league" not in client.get(f"/join/{website.invite_token(2)}").data


# ── The setup, from the pages ────────────────────────────────────────────────

def test_the_whole_setup(browser):
    sign_in(browser, NEW_COMMISSIONER)
    status, said = send(browser, address(EMPTY, "start"))
    assert db.one("SELECT status FROM leagues WHERE id = 3")[0] == "setup"
    for name in ("One", "Two", "Three"):
        assert "The team is in" in send(browser, address(EMPTY, "teams/add"), team_name=name)[1]
    teams = users.teams_in(EMPTY)
    assert "already has that name" in send(browser, address(EMPTY, "teams/add"), team_name="one")[1]
    assert "The team is gone" in send(browser, address(EMPTY, f"teams/{teams[2]['id']}/delete"))[1]
    league_people.join(league_people.new_invite(EMPTY, teams[1]["id"], 92, FRIDAY), STRANGER, "", FRIDAY)
    assert "Saved" in send(browser, address(EMPTY, "teams"), **{f"manager-{teams[0]['id']}": "92", f"name-{teams[0]['id']}": "First"})[1]
    assert [(team["name"]) for team in users.teams_in(EMPTY)] == ["First", "Two"] and users.membership(EMPTY, 92)["fantasy_team_id"] == teams[0]["id"]

    form = rules_form(EMPTY, name="New League", teams="2", **{"playoffs.teams": "2", "trades.veto_votes": "0"})
    assert "Saved" in send(browser, address(EMPTY, "rules"), **form)[1]
    assert "fixture list gives" in send(browser, address(EMPTY, "weeks/refresh"))[1]
    assert "own time" in send(browser, address(EMPTY, "date"), draft_day="2027-05-20", draft_time="20:00")[1]
    assert "Everything is set" in send(browser, address(EMPTY, "start"))[1]
    assert users.league(EMPTY)["status"] == "drafting"
    assert "setup is open again" in send(browser, address(EMPTY, "back-to-setup"))[1]


def test_test_weeks_from_the_page(browser):
    sign_in(browser, NEW_COMMISSIONER)
    page = address(EMPTY, "weeks")
    assert "Only trying things out" not in text_of(browser.get(page))                        # there are fixtures
    db.query("DELETE FROM league_competitions WHERE league_id = ?", (EMPTY,))
    db.query("""INSERT INTO competitions (id, code, year, split, name, region, time_zone)
                VALUES (77, 'LCK', 2028, 'Cup', 'LCK Cup 2028', 'Korea', 'Asia/Seoul')""")
    db.query("INSERT INTO league_competitions (league_id, competition_id, position) VALUES (?, 77, 1)", (EMPTY,))
    db.query("DELETE FROM fantasy_weeks WHERE league_id = ?", (EMPTY,))
    assert "Only trying things out" in text_of(browser.get(page))
    said = send(browser, address(EMPTY, "weeks/test"))[1]
    assert "test weeks are added" in said and "only for testing" in said and "Only trying things out" not in said
    assert "weeks stay as they are" in send(browser, address(EMPTY, "weeks/refresh"))[1]
    assert "Test weeks are only for" in send(browser, address(EMPTY, "weeks/test"))[1]


def test_somebody_who_runs_the_league(browser):
    sign_in(browser, COMMISSIONER)
    assert "Saved" in send(browser, address(RUNNING, "members/3"), runs_it="1")[1]
    assert users.membership(RUNNING, 3)["role"] == "commissioner"
    assert "is out" in send(browser, address(RUNNING, "members/5/remove"))[1]
    assert users.membership(RUNNING, 5) is None and users.membership(FINISHED, 5)
    assert browser.get(address(RUNNING, "members/91")).status_code == browser.post(address(RUNNING, "members/91/remove")).status_code == 404
    assert "1 without a manager" in text_of(browser.get(address(RUNNING, "")))
    assert send(browser, address(RUNNING, "members/2/remove"))[1] and users.membership(RUNNING, 2) is None
    assert browser.get(address(RUNNING, "")).status_code == 404
    sign_in(browser, 3)
    assert send(browser, address(RUNNING, "members/3"))[0] == 302 and users.membership(RUNNING, 3)["role"] == "commissioner"


# ── A running season ─────────────────────────────────────────────────────────

def test_a_new_rule_in_the_season(browser):
    sign_in(browser, COMMISSIONER)
    before = everything_in(FINISHED)
    assert "No rule has changed" in send(browser, address(RUNNING, "rules"), **rules_form(RUNNING, name="The Rift Regulars"))[1]
    said = send(browser, address(RUNNING, "rules"), **rules_form(RUNNING, name="The Rift Regulars", **{"scoring.kill": "4"}))[1]
    assert "start on Mon 17 May" in said
    assert rules.for_day(RUNNING, "2027-05-16")["scoring"]["kill"] == 3 and rules.for_day(RUNNING, "2027-05-17")["scoring"]["kill"] == 4
    sign_in(browser, MANAGER)
    assert "Kill: 3 to 4" in text_of(browser.get(f"/l/{RUNNING}/rules")) and "Kill: 3 to 4" in text_of(browser.get(f"/l/{RUNNING}/history"))
    assert everything_in(FINISHED) == before


def test_the_form_can_not_change_what_the_draft_fixed(browser):
    sign_in(browser, COMMISSIONER)
    before = rules.for_day(RUNNING, "9999-12-31")["season"]
    browser.post(address(RUNNING, "rules"), data=rules_form(RUNNING, **{"season.roster": "Any three players", "season.format": "points"}))
    assert rules.for_day(RUNNING, "9999-12-31")["season"] == before


def test_weeks_by_hand(browser):
    sign_in(browser, COMMISSIONER)
    path = address(RUNNING, "weeks/add")
    assert "after today" in send(browser, path, starts_on="2027-05-14", ends_on="2027-05-20")[1]
    assert "first and the last day" in send(browser, path, starts_on="2027-06-07", ends_on="")[1]
    number = len(store.weeks(RUNNING))
    send(browser, path, starts_on="2027-05-18", ends_on="2027-05-20")                             # on top of week 7
    assert len(store.weeks(RUNNING)) == number
    assert "week is added" in send(browser, path, starts_on="2027-06-07", ends_on="2027-06-13", label="Replays")[1]
    assert store.weeks(RUNNING)[-1]["label"] == "Replays"


def test_a_week_that_is_not_over_can_not_be_closed(browser):
    sign_in(browser, COMMISSIONER)
    send(browser, address(RUNNING, "weeks/7/close"))
    assert store.weeks(RUNNING)[6]["finalised_at"] is None


def test_putting_a_team_right(browser):
    sign_in(browser, COMMISSIONER)
    before = {(row["fantasy_team_id"], row["name"]): row for row in store.owned(RUNNING)}
    out = next(row for (team_id, _), row in before.items() if team_id == 200 and row["role"] == "Mid")
    theirs = next(row for (team_id, _), row in before.items() if team_id == 201 and row["role"] == "Mid")
    path, swap = address(RUNNING, "rosters/200"), {"out": f"player:{out['player_id']}", "in": f"player:{theirs['player_id']}"}
    assert "Say why" in send(browser, path, **swap)[1]
    assert "Choose somebody" in send(browser, path, why="Nothing")[1]
    assert "in the history" in send(browser, path, **swap, why="Agreed before the lock")[1]
    owner = {row["player_id"]: row["fantasy_team_id"] for row in store.owned(RUNNING)}
    assert owner[theirs["player_id"]] == 200 and owner[out["player_id"]] == 201
    sign_in(browser, MANAGER)
    assert "Agreed before the lock" in text_of(browser.get(f"/l/{RUNNING}/history"))
    assert browser.get(address(RUNNING, "rosters/100")).status_code == 403


def test_another_leagues_things_in_the_address(browser):
    sign_in(browser, COMMISSIONER)
    assert browser.get(address(RUNNING, "rosters/100")).status_code == 404
    assert browser.post(address(RUNNING, "teams/100/delete")).status_code == 404
    assert browser.get(address(RUNNING, "members/92")).status_code == 404


# ── The end and the next beginning ───────────────────────────────────────────

def test_closing_and_starting_again(browser):
    db.query("""INSERT INTO competitions (id, code, year, split, name, region, time_zone, starts_on, ends_on)
                VALUES (3, 'LEC', 2027, 'Summer', 'LEC 2027 Summer', 'Europe', 'Europe/Berlin', '2027-07-17', '2027-09-01')""")
    sign_in(browser, COMMISSIONER)
    assert "Close this season first" in send(browser, address(RUNNING, "next"))[1]
    assert "Tick the box" in send(browser, address(RUNNING, "close"), champion="201")[1]
    assert "season is over" in send(browser, address(RUNNING, "close"), champion="201", sure="1")[1]
    assert users.league(RUNNING)["status"] == "complete"
    assert "Faker It Till You Make It" in text_of(browser.get(f"/l/{RUNNING}/history"))
    assert browser.post(address(RUNNING, "rules"), data=rules_form(RUNNING)).status_code == 409

    asked = set(re.findall(r'<(?:input|select)[^>]*name="([^"]+)"', browser.get(address(RUNNING, "next")).get_data(as_text=True)))
    assert asked == {"csrf_token", "competition_id", "draft_day", "draft_time"}                  # carry-forward: nothing else is asked
    status, said = send(browser, address(RUNNING, "next"), competition_id="3", draft_day="2027-07-10", draft_time="19:00")
    new_id = store.next_league(RUNNING)["id"]
    assert status == 302 and "next season is ready" in said and len(users.teams_in(new_id)) == 8
    assert browser.get(address(RUNNING, "next")).location.endswith(f"/l/{new_id}/manage/")
    sign_in(browser, MANAGER)
    assert browser.get(f"/l/{new_id}/rules").status_code == 200 and f"/l/{new_id}/" in browser.get(f"/l/{RUNNING}/history").get_data(as_text=True)


def test_a_finished_league_can_still_let_somebody_look(browser):
    sign_in(browser, COMMISSIONER)
    assert "new link" in send(browser, address(FINISHED, "invites/new"))[1]
    assert "Saved" in send(browser, address(FINISHED, "teams"), **{"manager-100": "3", "manager-101": "2", "name-100": "Changed"})[1]
    assert users.membership(FINISHED, 3)["fantasy_team_id"] == 100 and users.teams_in(FINISHED)[0]["name"] != "Changed"


def test_the_first_page_says_what_is_missing(browser):
    sign_in(browser, NEW_COMMISSIONER)
    said = text_of(browser.get(address(EMPTY, "")))
    assert "Before the draft" in said and "no weeks to play yet" in said and "Everything is set" not in said
    assert leagues.checklist(EMPTY, FRIDAY)


def test_the_history_puts_the_draft_where_it_belongs_in_time(browser):
    in_april = 1_807_351_200_000                         # 2027-04-10 10:00
    db.query("UPDATE draft_selections SET made_ms = ? WHERE league_id = ?", (in_april, RUNNING))
    db.query("INSERT INTO league_log (league_id, at, user_id, action, message) VALUES (?, '2027-03-01T10:00:00Z', NULL, 'note', 'Long before the draft')", (RUNNING,))
    db.query("INSERT INTO league_log (league_id, at, user_id, action, message) VALUES (?, '2027-06-30T10:00:00Z', NULL, 'note', 'Long after the draft')", (RUNNING,))
    sign_in(browser, MANAGER)
    said = text_of(browser.get(f"/l/{RUNNING}/history"))
    assert said.index("Long after the draft") < said.index("picks.") < said.index("Long before the draft")
