"""The pro matches of a week, the pro teams' tables and the page of one series, on the real website."""

import re

import pytest

from database import connection as db
from tests.league_maker import make_league_of, match_day
from tests.test_week_page import (ALEX, EMPTY, FINISHED, NEWCOMER, PRIYA, RUNNING, STRANGER, WATCHER, read,
                                  seven)  # noqa: F401  seven is a fixture
from tests.website import sign_in


@pytest.mark.parametrize("address", ["/matches", "/matches?week=2"])
def test_everybody_in_the_league_and_nobody_else(season_app, address):
    client = season_app.test_client()
    assert client.get(f"/l/{RUNNING}{address}").status_code == 302
    for user, league, status in ((STRANGER, RUNNING, 404), (NEWCOMER, RUNNING, 404),
                                 (ALEX, RUNNING, 200), (PRIYA, RUNNING, 200), (WATCHER, RUNNING, 200),
                                 (ALEX, FINISHED, 200), (WATCHER, FINISHED, 200)):
        sign_in(client, user)
        assert client.get(f"/l/{league}{address}").status_code == status, (user, league)


def test_a_league_without_weeks_sees_what_is_played_now(season_app):
    client = season_app.test_client()
    text = read(client, NEWCOMER, f"/l/{EMPTY}/matches")
    assert "Around today" in text and "LCK table" in text
    assert client.get(f"/l/{EMPTY}/matches?week=1").status_code == 404


def test_this_week_with_your_players(season_app):
    client = season_app.test_client()
    text = read(client, ALEX, "/l/2/matches")
    assert "Week 6: 6 of 10 series counted" in text
    assert "You Ruler, Bluffing, GEN Tom DuDu, deokdam" in text                  # a match that has been played
    assert "11:00 You Doran, Kanavi Tom Zeka, HLE" in text                       # and one still to come
    assert "Every series is a best of three. Times are in your time zone, Europe/London." in text
    assert "Nobody from your matchup" not in read(client, WATCHER, "/l/2/matches")


def test_a_match_stands_on_the_readers_own_day(season_app):
    """Wednesday 08:00 UTC is Tuesday evening on Hawaii and Wednesday afternoon in Seoul."""
    client = season_app.test_client()
    db.query("UPDATE users SET time_zone = 'Pacific/Honolulu' WHERE id = 2")
    text = read(client, ALEX, "/l/2/matches")
    assert "Tue 11 May" in text and "22:00" in text and "Tue 11 May" not in read(client, PRIYA, "/l/2/matches")
    db.query("UPDATE users SET time_zone = 'Asia/Seoul' WHERE id = 2")
    assert "17:00" in read(client, ALEX, "/l/2/matches")


def test_the_pro_table_counts_series_and_games(season_app):
    text = read(season_app.test_client(), ALEX, "/l/2/matches")
    part = text[text.index("LCK table"):]
    rows = re.findall(r"(\d+)–(\d+) (\d+)–(\d+)", part)
    assert len(rows) == 10
    assert sum(int(row[0]) for row in rows) == sum(int(row[1]) for row in rows) == \
        db.one("SELECT COUNT(*) FROM pro_series WHERE competition_id = 2 AND state = 'finished'")[0]
    assert [int(row[0]) for row in rows] == sorted((int(row[0]) for row in rows), reverse=True)


def test_one_series(season_app):
    client = season_app.test_client()
    number = db.one("SELECT id FROM pro_series WHERE competition_id = 2 AND state = 'finished' ORDER BY match_date DESC, id DESC")["id"]
    text = read(client, ALEX, f"/l/2/matches/{number}")
    assert "T1 v BNK FearX" in text and "Game 1" in text and "Game 2" in text and "Gank Me Later" in text
    assert "A series pays the same however many games it took" in text
    coming = db.one("SELECT id FROM pro_series WHERE competition_id = 2 AND state = 'scheduled'")["id"]
    assert "No games yet" in read(client, ALEX, f"/l/2/matches/{coming}")
    old = db.one("SELECT id FROM pro_series WHERE competition_id = 1")["id"]
    for wrong in (99999, old):                                                   # 2026 is not a competition of this league
        assert client.get(f"/l/2/matches/{wrong}").status_code == 404
    db.query("UPDATE pro_series SET state = 'cancelled' WHERE id = ?", (number,))
    assert client.get(f"/l/2/matches/{number}").status_code == 404


def test_a_blank_statistic_is_a_question_mark_and_not_a_nought(season_app):
    number = db.one("SELECT id FROM pro_series WHERE competition_id = 2 AND state = 'finished'")["id"]
    db.query("""UPDATE player_games SET deaths = NULL, cs = NULL
                WHERE game_id = (SELECT id FROM pro_games WHERE series_id = ? AND game_no = 1)""", (number,))
    assert re.search(r"\d+/\?/\d+ \?", read(season_app.test_client(), ALEX, f"/l/2/matches/{number}"))


@pytest.mark.parametrize("best_of, sentence", [(1, "Every match is a single game."), (3, "Every series is a best of three."),
                                               (5, "Every series is a best of five.")])
def test_a_match_of_any_length(seven, best_of, sentence):
    make_league_of(2)
    db.query("UPDATE pro_series SET best_of = ? WHERE competition_id = 2", (best_of,))
    assert sentence in read(seven, 700, "/l/7/matches")


def test_two_competitions_with_groups_and_a_team_that_is_out(seven):
    make_league_of(2)
    db.query("""INSERT INTO competitions (id, code, year, split, name, region, kind, time_zone)
                VALUES (41, 'Worlds', 2027, 'Main event', 'Worlds 2027', 'International', 'international', 'Europe/Berlin')""")
    db.query("INSERT INTO league_competitions (league_id, competition_id, position) VALUES (7, 41, 2)")
    db.query("INSERT INTO competition_teams VALUES (41, 1, 'Group A', NULL), (41, 2, 'Group B', '2027-04-01T10:00:00Z')")
    db.query("""INSERT INTO pro_series (competition_id, team_a_id, team_b_id, best_of, match_date, state)
                VALUES (41, 1, 2, 2, ?, 'scheduled')""", (match_day(1),))
    text = read(seven, 700, "/l/7/matches")
    assert "Pro matches" in text and "Worlds table, Group A" in text and "Worlds table, Group B" in text
    assert "No time yet Worlds" in text and " Out " in text
