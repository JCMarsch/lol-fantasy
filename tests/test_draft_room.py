"""The page of the draft room as the server sends it: who may see it, in every kind of league, and what is in it.

What people do in the room is tested in real browsers, in tests/browser/. The rules are in test_draft.py and test_draft_http.py.
"""

import json
import re

import pytest

from database import connection as db
from services import draft, projections
from services.draft_board import key_of
from tests import draft_helpers as h
from tests.website import sign_in

COMMISSIONER, MANAGER, WATCHER, OUTSIDER, NEWCOMER = 2, 3, 90, 91, 92
FINISHED, RUNNING, EMPTY = 1, 2, 3


def data_of(page):
    """What the scripts of the room start with."""
    return json.loads(re.search(r'<script type="application/json" id="draft-data">(.*?)</script>', page, re.S)[1])


def open_room(client, user_id, address="/l/1/draft"):
    sign_in(client, user_id)
    answer = client.get(address)
    assert answer.status_code == 200, answer.data
    return answer.get_data(as_text=True)


@pytest.fixture
def league(tmp_path, monkeypatch):
    """league(teams=2) builds league 1 for a draft and gives a browser."""
    def make(**options):
        monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "draft.db"))
        h.build(tmp_path / "draft.db", **options)
        return h.make_app().test_client()
    return make


# ── Who may see it ───────────────────────────────────────────────────────────

def test_everybody_in_the_league_and_nobody_else(season_app):
    client = season_app.test_client()
    assert client.get(f"/l/{RUNNING}/draft").status_code == 302                 # not signed in
    for league_id in (FINISHED, RUNNING):
        for user_id, status in ((COMMISSIONER, 200), (MANAGER, 200), (WATCHER, 200), (OUTSIDER, 404), (1, 404)):
            sign_in(client, user_id)
            assert client.get(f"/l/{league_id}/draft").status_code == status, (league_id, user_id)
    sign_in(client, MANAGER)
    assert client.get(f"/l/{EMPTY}/draft").status_code == 404


@pytest.mark.parametrize("path", ["draft/state", "draft/players", "draft/mock"])
def test_what_the_room_asks_for_is_for_the_league_only(season_app, path):
    """Commissioner, manager, member without a team, outsider. NEWCOMER is the commissioner of the empty league."""
    client = season_app.test_client()
    inside = {FINISHED: (COMMISSIONER, MANAGER, WATCHER), RUNNING: (COMMISSIONER, MANAGER, WATCHER), EMPTY: (NEWCOMER,)}
    for league_id, people in inside.items():
        for user_id in (COMMISSIONER, MANAGER, WATCHER, OUTSIDER, NEWCOMER):
            sign_in(client, user_id)
            answer = client.get(f"/l/{league_id}/{path}")
            if user_id not in people:
                assert answer.status_code == 404, (league_id, user_id)
            else:
                assert answer.status_code in (200, 302), (league_id, user_id, answer.data)


def test_the_room_of_a_league_that_has_just_been_made(season_app):
    page = open_room(season_app.test_client(), NEWCOMER, f"/l/{EMPTY}/draft")
    data = data_of(page)
    assert data["state"]["status"] == "lobby" and data["commissioner"] and data["painted"] is None
    assert data["state"]["scheduled_at"] is None


@pytest.mark.parametrize("league_id, over", [(FINISHED, True), (RUNNING, False)])
def test_an_old_draft_can_still_be_read(season_app, league_id, over):
    data = data_of(open_room(season_app.test_client(), MANAGER, f"/l/{league_id}/draft"))
    state = data["state"]
    assert state["status"] == "complete" and data["season_over"] == over
    mine = {tuple(pick["item"]) for pick in state["picks"] if pick["team"] == data["me"]}
    assert {tuple(slot["item"]) for slot in state["line_ups"][str(data["me"])]} == mine
    assert state["first_up"] is None                                            # that week was long ago


def test_a_league_without_rules_says_what_is_missing(league):
    client = league(teams=2)
    db.query("DELETE FROM league_rules WHERE league_id = 1")
    for user_id in (1, 2, h.NO_TEAM):
        assert "The draft has no rules yet. The commissioner sets them first." in open_room(client, user_id)
    answer = client.get("/l/1/draft/state")
    assert answer.status_code == 404 and answer.get_json()["error"] == "no_rules"
    assert not db.query("SELECT 1 FROM drafts")                                 # looking has not opened a lobby


# ── What the page gets ───────────────────────────────────────────────────────

def test_only_the_commissioner_gets_what_the_team_on_the_clock_cannot_take(league):
    client = league(teams=2)
    draft.kick_off(1, draft.open_lobby(1), h.points(), 1)
    for number in range(4):                                                     # turn 5 is team 1's, and they have a flex
        turn = draft.real_draft(1)["turn_no"]
        team_id = [1, 2, 2, 1][number]
        draft.pick(1, 1, turn, team_id, h.free("Mid"), f"token-{number}", team_id)
    assert data_of(open_room(client, 1))["state"]["blocked_for_them"].keys() == {"Mid"}
    assert "blocked_for_them" not in data_of(open_room(client, 2))["state"]


def test_the_room_opens_with_the_painting_of_the_suggested_player(league):
    client = league(teams=2)
    draft.kick_off(1, draft.open_lobby(1), h.points(), 1)
    data = data_of(open_room(client, 1))
    assert data["painted"] == key_of(data["state"]["suggested"]["item"])
    assert data_of(open_room(client, h.NO_TEAM))["painted"]                     # somebody without a team sees one as well


def test_the_people_are_the_whole_pool_best_first(league, monkeypatch):
    client = league(teams=2)
    best = h.points()
    monkeypatch.setattr(projections, "for_items", lambda league_id, items, day: {item: best[key_of(item)] for item in items})
    people = data_of(open_room(client, 1))["people"]
    assert len(people) == 60
    assert [person["points"] for person in people] == sorted((person["points"] for person in people), reverse=True)
    sign_in(client, 1)
    assert [one["key"] for one in client.get("/l/1/draft/players").get_json()["players"]] == [one["key"] for one in people]


def test_the_way_back_and_on(league):
    links = data_of(open_room(league(teams=2), 1))["links"]
    assert links["home"] == "/l/1/" and links["admin"] == "/l/1/manage/"
    assert links["team"] and links["correct"]


def test_the_news_calls_people_what_the_rest_of_the_page_calls_them(league):
    """The board says "User 1" for every pick. Above it stood "Team1 drafted Mid1", and nobody knows by heart whose that is."""
    client = league(teams=2)
    draft.kick_off(1, draft.open_lobby(1), h.points(), 1)
    draft.pick(1, 1, 1, 1, h.free("Mid"), "token-1", 1)
    state = data_of(open_room(client, 2))["state"]
    assert state["teams"][0]["who"] == "User 1"
    assert state["feed"][-1]["text"] == "User 1 drafted Mid1."


# ── The ways into the room ───────────────────────────────────────────────────

def test_this_week_leads_to_the_draft_before_the_season(league):
    client = league(teams=2)
    before = open_room(client, 2, "/l/1/")
    assert "The draft comes first" in before and 'href="/l/1/draft"' in before
    draft.kick_off(1, draft.open_lobby(1), h.points(), 1)
    now = open_room(client, 2, "/l/1/")
    assert "The draft is on now" in now and 'href="/l/1/draft"' in now


def test_whoever_runs_the_league_finds_the_teams_from_this_week(league):
    client = league(teams=2)
    db.query("UPDATE leagues SET status = 'setup' WHERE id = 1")
    links = ['href="/l/1/manage/teams"', 'href="/l/1/manage/invites"', 'href="/l/1/manage/"']
    assert all(link in open_room(client, 1, "/l/1/") for link in links)
    assert not any(link in open_room(client, 2, "/l/1/") for link in links)


def test_the_admin_page_leads_to_the_draft_in_setup_and_after(league):
    client = league(teams=2)
    assert 'href="/l/1/draft"' in open_room(client, 1, "/l/1/manage/")
    db.query("UPDATE leagues SET status = 'setup' WHERE id = 1")
    assert 'href="/l/1/draft"' in open_room(client, 1, "/l/1/manage/")
