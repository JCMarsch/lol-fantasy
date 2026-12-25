"""What a second reading of My team, the Players list and the player pages found: suggestions that would not come true,
and sentences and averages that were not quite right."""

import pytest
from flask import template_rendered

from database import connection as db
from services import draft, moves, player_facts, projections, scoring, trades
from tests import draft_helpers
from tests.season_2027 import player, pro_team_item
from tests.test_moves import change_rules
from tests.test_week_page import ALEX, PRIYA, read

TUESDAY, FRIDAY = "2027-05-11T18:00:00Z", "2027-05-14T17:40:00Z"


def suggested(now, team_id=200):
    """The names of everybody who is suggested to this team."""
    better = player_facts.swaps(player_facts.board(2, now, team_id))
    return {person["name"] for options in better.values() for person in options}


def on_waivers(name, until):
    db.query("""INSERT INTO waivers (league_id, player_id, dropped_by_team_id, dropped_at, clears_at, status)
                VALUES (2, ?, 202, '2027-05-11T17:00:00Z', ?, 'open')""", (player(name)[1], until))


# ── Suggestions that would not come true ─────────────────────────────────────

def test_a_claim_that_comes_after_the_lock_is_not_worth_anything_this_week(season_tuesday):
    """Rosters lock at 22:00 UTC. A claim that is settled after that counts for the week after."""
    assert "Namgung" in suggested(TUESDAY)
    on_waivers("Namgung", "2027-05-11T21:00:00Z")
    assert "Namgung" in suggested(TUESDAY)
    db.query("UPDATE waivers SET clears_at = '2027-05-12T17:00:00Z' WHERE player_id = ?", (player("Namgung")[1],))
    assert "Namgung" not in suggested(TUESDAY)


@pytest.fixture
def no_lock(season):
    """The same Friday in a league without a weekly lock. The match that Namgung's pro team plays today has begun."""
    change_rules(lock={"mode": "day"}, waivers={"mode": "rolling", "hours": 24})
    db.query("""UPDATE fantasy_weeks SET locks_at = NULL, unlocks_at = NULL, claims_at = NULL
                WHERE league_id = 2 AND finalised_at IS NULL""")
    brion = pro_team_item("HANJIN BRION")[1]
    match = db.one("""SELECT id FROM pro_series WHERE competition_id = 2 AND state <> 'finished' AND ? IN (team_a_id, team_b_id)
                      ORDER BY match_date LIMIT 1""", (brion,))["id"]
    db.query("UPDATE pro_series SET match_date = '2027-05-14', starts_at = '2027-05-14T15:00:00Z' WHERE id = ?", (match,))


def test_without_a_lock_only_matches_count_that_are_still_to_begin(no_lock, season_app):
    """A move made on Friday evening counts from Saturday. What is on already is not projected for a newcomer."""
    found = player_facts.board(2, FRIDAY, 200)
    namgung = found["people"][player("Namgung")]
    assert found["week"]["week_no"] == 6 and found["situation"]["counts_from"] == "2027-05-15"
    assert namgung["upcoming"] == [] and namgung["projected"] == 0 and "Namgung" not in suggested(FRIDAY)
    page = read(season_app.test_client(), ALEX, f"/l/2/moves/new?add={moves.item_code(player('Namgung'))}")
    bluffing = found["people"][player("Bluffing")]["projected"]
    assert f"{bluffing:.1f} −{bluffing:.1f}" in page                                # the page that does it says the same


def test_without_a_lock_a_claim_has_to_be_settled_before_the_matches(no_lock):
    found = player_facts.board(2, FRIDAY, 200)
    better = {person["item"] for options in player_facts.swaps(found).values() for person in options}
    person = found["people"][player("Taeyoon")]
    person.update(instead_of=player("Ruler"), gain=30, average=99, sure="good")
    assert person in player_facts.swaps(found)[player("Ruler")] and person["item"] not in better
    first_match = person["upcoming"][0]["match_date"]
    person["settled_at"] = f"{first_match}T03:00:00Z"
    assert person not in player_facts.swaps(found).get(player("Ruler"), [])


def test_without_a_lock_a_trade_moves_only_the_matches_that_are_still_to_begin(no_lock):
    """Namgung's match of today is on already. Whoever has them now keeps those points, so the trade is not about them."""
    db.query("UPDATE roster_spots SET player_id = ? WHERE league_id = 2 AND player_id = ? AND to_date IS NULL",
             (player("Namgung")[1], player("Bluffing")[1]))
    gives, gets = [player("Namgung")], [player("Career")]
    found = trades.compare(2, 200, 203, gives, gets, FRIDAY)
    first = found["weeks"][0]
    assert first["label"] == "Week 6" and found["each"][gives[0]] == 0 != projections.still_to_come(
        2, gives, "2027-05-10", "2027-05-16")[gives[0]]
    assert first["change"] == found["each"][gets[0]]
    assert first["first"][1] - first["first"][0] == pytest.approx(first["change"])


def test_a_trade_after_the_last_match_of_a_week_is_about_the_next_week(no_lock):
    """Sunday evening: every match of week 6 has begun, so a trade that goes through now first counts in week 7."""
    db.query("""UPDATE pro_series SET match_date = '2027-05-16', starts_at = '2027-05-16T09:00:00Z'
                WHERE competition_id = 2 AND state <> 'finished' AND match_date BETWEEN '2027-05-10' AND '2027-05-16'""")
    sunday = "2027-05-16T20:00:00Z"
    gives, gets = [player("Ruler")], [player("Gumayusi")]
    found = trades.compare(2, 200, 203, gives, gets, sunday)
    assert found["weeks"][0]["label"] == "Week 7" == moves.situation(2, sunday)["week"]["label"]
    assert found["each"][gives[0]] > 0


# ── A finished season stays as it was ────────────────────────────────────────

def test_games_of_a_later_season_do_not_change_a_finished_one(season_app):
    """League 1 ended in 2026. Its list still says what everybody did up to its last day."""
    last_day = db.one("SELECT MAX(ends_on) AS day FROM fantasy_weeks WHERE league_id = 1")["day"]
    games = db.query("""SELECT x.* FROM player_games x JOIN pro_games g ON g.id = x.game_id JOIN pro_series s ON s.id = g.series_id
                        WHERE x.player_id = ? AND s.match_date <= ? ORDER BY s.match_date DESC, s.id DESC, g.game_no DESC LIMIT 20""",
                     (player("Ruler")[1], last_day))
    weights = player_facts.rules.for_day(1, last_day)["scoring"]
    by_hand = sum(scoring.player_points(game, weights) for game in games) / len(games)
    ruler = player_facts.board(1, FRIDAY)["people"][player("Ruler")]
    assert ruler["average"] == pytest.approx(by_hand, abs=.01)
    assert ruler["average"] != player_facts.board(2, FRIDAY)["people"][player("Ruler")]["average"]


# ── Figures that the source has not given yet ────────────────────────────────

def test_a_blank_is_not_a_nought(season_app):
    """The last two games have arrived without their figures. The averages are those of all other games."""
    ruler = player("Ruler")
    before = player_facts.story(2, ruler, FRIDAY, [])["games"]
    blank = [game["game_id"] for game in before[-2:]]
    whole = [game["points"] for game in before[:-2]]
    for game_id in blank:
        db.query("UPDATE player_games SET kills = NULL, cs = NULL WHERE game_id = ? AND player_id = ?", (game_id, ruler[1]))
    games = player_facts.story(2, ruler, FRIDAY, [])["games"]
    figures = player_facts.season_figures(2, ruler, "ADC", games, FRIDAY)
    assert len(games) == len(before) and figures["points"]["value"] == pytest.approx(sum(whole) / len(whole))
    db.query("UPDATE player_games SET kills = NULL, deaths = NULL, assists = NULL, cs = NULL WHERE player_id = ?", (ruler[1],))
    games = player_facts.story(2, ruler, FRIDAY, [])["games"]
    assert player_facts.season_figures(2, ruler, "ADC", games, FRIDAY)["points"]["value"] is None
    text = read(season_app.test_client(), ALEX, f"/l/2/players/{ruler[1]}")
    assert "too few" not in text and "Points a game" not in text


# ── Sentences ────────────────────────────────────────────────────────────────

def test_the_painting_is_of_the_one_the_headline_is_about(season_app, season_tuesday):
    """Not of the player with the weakest place, who has to wait while somebody else isn't playing at all."""
    painted = []
    client = season_app.test_client()
    with template_rendered.connected_to(lambda sender, template, context, **more: painted.append(context.get("star")), season_app):
        assert "Support could be stronger" in read(client, ALEX, "/l/2/team")
        db.query("UPDATE competition_players SET active = 0 WHERE player_id = ?", (player("Doran")[1],))
        assert "Doran isn't playing" in read(client, ALEX, "/l/2/team")
    assert [item for item in painted if item] == [player("Bluffing"), player("Doran")]


def test_asking_for_somebody_does_not_make_them_the_best(season_app, season_tuesday):
    """Alex has asked for Duro, and would do better with Namgung. Once nobody is clearly better, the page only says
    that the move is in, not that it is the best one."""
    db.query("UPDATE competition_players SET active = 0 WHERE player_id = ?", (player("Namgung")[1],))
    text = read(season_app.test_client(), ALEX, "/l/2/team")
    assert "Your move is in" in text and "best player for you" not in text
    assert "Nobody else who is free would clearly do better" in read(season_app.test_client(), ALEX, "/l/2/players")


def test_a_claim_says_when_it_is_settled(season_app):
    """Rosters open on Sunday, but the claims for somebody on waivers are only settled on Tuesday."""
    on_waivers("Namgung", "2027-05-18T21:00:00Z")
    text = read(season_app.test_client(), ALEX, f"/l/2/players/{player('Namgung')[1]}")
    assert "On waivers until Tue 18 May, 22:00" in text and "it happens Sun 16 May" not in text


def test_a_week_that_has_not_begun_is_not_this_week(season_app, set_clock):
    """After a break of ten days the next week is not "this week" yet."""
    set_clock(2027, 5, 11, 18, 0)
    db.query("""UPDATE fantasy_weeks SET starts_on = '2027-05-20', ends_on = '2027-05-23', locks_at = '2027-05-19T22:00:00Z',
                claims_at = '2027-05-19T21:00:00Z' WHERE league_id = 2 AND week_no = 7""")
    db.query("""UPDATE fantasy_weeks SET finalised_at = '2027-05-11T00:00:00Z', ends_on = '2027-05-10', locks_at = '2027-05-10T00:00:00Z',
                unlocks_at = '2027-05-10T20:00:00Z' WHERE league_id = 2 AND week_no = 6""")
    text = read(season_app.test_client(), ALEX, "/l/2/players")
    assert "is worth +" in text and "in week 7" in text and "this week" not in text


def test_my_team_says_that_the_draft_is_running_before_the_first_pick(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "draft.db"))
    draft_helpers.build(tmp_path / "draft.db")
    client = draft_helpers.make_app().test_client()
    assert "Before the draft" in read(client, 2, "/l/1/team")
    draft.kick_off(1, draft.open_lobby(1, 1), draft_helpers.points(), 1)
    text = read(client, 2, "/l/1/team")
    assert "The draft is running" in text and "Enter draft room" in text and "Before the draft" not in text
    db.query("UPDATE drafts SET status = 'paused' WHERE league_id = 1")
    assert "The draft is paused" in read(client, 2, "/l/1/team")


# ── Checks that were missing ─────────────────────────────────────────────────

def test_nobody_sees_what_another_team_has_asked_for(season_app, season_tuesday):
    """Alex and Beth have claimed Duro. That is their own business."""
    duro = player("Duro")
    assert player_facts.board(2, TUESDAY, 200)["people"][duro]["asked"]
    assert not player_facts.board(2, TUESDAY, 201)["people"][duro]["asked"]
    client = season_app.test_client()
    assert " Asked" in read(client, ALEX, "/l/2/players") and " Asked" not in read(client, PRIYA, "/l/2/players")


def test_a_trade_is_no_goodbye(season):
    """Somebody who goes straight from one team to another was never let go."""
    traded = db.one("""SELECT i.player_id FROM trades t JOIN trade_items i ON i.league_id = t.league_id AND i.trade_id = t.id
                       WHERE t.league_id = 2 AND t.status = 'completed' AND i.player_id IS NOT NULL""")["player_id"]
    assert [one["how"] for one in player_facts.ownership(2, ("player", traded))] == ["trade", "draft"]
    dropped = db.one("""SELECT player_id FROM waivers w WHERE league_id = 2 AND status = 'cleared' AND player_id NOT IN
                        (SELECT player_id FROM roster_now WHERE league_id = 2 AND player_id IS NOT NULL)""")["player_id"]
    assert player_facts.ownership(2, ("player", dropped))[0]["how"] == "left"


def test_your_list_stands_beside_the_players(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "draft.db"))
    draft_helpers.build(tmp_path / "draft.db")
    draft.set_queue(1, draft.open_lobby(1, 1), 2, [("player", 3), ("player", 1)], [])
    names = [db.one("SELECT name FROM players WHERE id = ?", (number,))["name"] for number in (3, 1)]
    client = draft_helpers.make_app().test_client()
    text = read(client, 2, "/l/1/players")
    assert f"1 {names[0]}" in text and f"2 {names[1]}" in text and "Take off" in text
    assert "Nobody yet. Add players" in read(client, 3, "/l/1/players")               # each has their own
