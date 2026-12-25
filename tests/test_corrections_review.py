"""What a second pair of eyes tried on the corrections by hand: results that disagree with their games, a source that
changes its mind, the playoffs and the champion, a season that is over, and files that are broken.

The season is that of tests/season_2027.py, as in tests/test_corrections.py.
"""

import random
import tracemalloc

import pytest

from database import connection as db
from database import pro
from integrations.base import SourceError
from integrations.leaguepedia import Leaguepedia
from integrations.oracle_csv import OracleCsv
from services import corrections, ingest, jobs, leagues, matchups, scoring
from tests import season_2027
from tests.season_2027 import FINISHED, RUNNING
from tests.test_corrections import (CHOVY, FAKER, GAME, GEN, PAGE_OF_FAKER, T1, facts, fetch, first_game, line,
                                    number_of, points, recorded, undo_newest)  # noqa: F401
from tests.test_manage import browser  # noqa: F401
from tests.test_pro_data import empty, imported, lck, wiki  # noqa: F401
from tests.test_site import admin, at_once, send, upload  # noqa: F401
from tests.website import SITE_ADMIN


def result(series_id):
    row = pro.series(series_id)
    return {row["team_a_id"]: row["wins_a"], row["team_b_id"]: row["wins_b"]}


# ── Points, worked out by hand ───────────────────────────────────────────────

def test_the_points_of_a_corrected_line_by_hand(admin, at_once):  # noqa: F811
    """T1 lost the series 1-2, so each of the three games counts for two thirds. In game 1 Faker gets 10/2/8 and 300 CS:
    30 - 2 + 12 + 15 = 55, and T1 lost that game. With T1 as its winner it is 57."""
    others = 0
    for row in db.query("""SELECT x.* FROM player_games x JOIN pro_games g ON g.id = x.game_id
                           WHERE g.series_id = 131 AND x.player_id = ? AND x.game_id <> ?""", (FAKER, GAME)):
        others += 3 * row["kills"] - row["deaths"] + 1.5 * row["assists"] + row["cs"] / 20 + 2 * row["win"]
    send(admin, PAGE_OF_FAKER, kills="10", deaths="2", assists="8", cs="300")
    assert points() == pytest.approx((55 + others) * 2 / 3, abs=.011)
    send(admin, f"games/{GAME}/winner", pro_team_id=T1)
    assert points() == pytest.approx((57 + others) * 2 / 3, abs=.011)


# ── A winner, and the result of the series ───────────────────────────────────

def test_undoing_a_winner_brings_back_a_result_that_was_right_all_along(admin, at_once):  # noqa: F811
    """The fixture list says 2-1 for Gen.G, but the statistics of one game name the wrong winner."""
    pro.set_winner(GAME, T1)
    before = facts()
    assert result(131) == {GEN: 2, T1: 1}
    send(admin, f"games/{GAME}/winner", pro_team_id=GEN)
    assert result(131) == {GEN: 2, T1: 1}
    undo_newest(admin)
    assert facts() == before


@pytest.mark.parametrize("first_undone", [1, 2])
def test_two_winners_in_one_match_undone_in_any_order(admin, first_undone):  # noqa: F811
    pro.set_winner(GAME, T1)                             # as above: the games say 1-2, the result says 2-1
    before = facts()
    other = db.one("SELECT game_id FROM team_games x JOIN pro_games g ON g.id = x.game_id "
                   "WHERE g.series_id = 131 AND g.id <> ? AND x.pro_team_id = ? AND x.win = 1", (GAME, GEN))["game_id"]
    corrections.correct_winner(GAME, GEN, SITE_ADMIN)
    corrections.correct_winner(other, T1, SITE_ADMIN)
    assert result(131) == {GEN: 1, T1: 2}
    corrections.undo(first_undone, SITE_ADMIN)
    corrections.undo(3 - first_undone, SITE_ADMIN)
    assert facts() == before


def test_the_source_corrects_the_winner_of_a_game_with_a_corrected_line(recorded, wiki):  # noqa: F811
    """Only the numbers were put right by hand. Who won is still the source's word, for this player too."""
    game_id, zeus = first_game(), number_of("Zeus")
    old = line(zeus, game_id)
    corrections.correct_line(game_id, zeus, zeus, {"kills": 11}, 1)
    [game] = wiki.rows("ScoreboardGames", GameId="LCK/2026 Season/Rounds 1-2_Week 1_1_1")
    game["WinTeam"] = game["Team2"] if game["WinTeam"] == game["Team1"] else game["Team1"]
    for row in wiki.rows("ScoreboardPlayers", GameId=game["GameId"]):
        row["PlayerWin"] = "Yes" if row["Team"] == game["WinTeam"] else "No"
    ingest.run(recorded, Leaguepedia())
    new = line(zeus, game_id)
    team = next(row for row in pro.team_lines(game_id) if row["pro_team_id"] == new["pro_team_id"])
    assert new["kills"] == 11 and new["corrected"] == 1
    assert new["win"] == team["win"] == 1 - old["win"]
    assert fetch(recorded) == (0, 0, 0)
    corrections.undo(1, 1)
    assert line(zeus, game_id) == {**old, "win": team["win"]} and fetch(recorded) == (0, 0, 0)


def test_undo_when_the_pro_team_has_left_the_match(recorded):
    """A team name was matched wrongly at first. The line that was corrected then has a team without a line."""
    game_id, zeus = first_game(), number_of("Zeus")
    before = line(zeus, game_id)
    corrections.correct_line(game_id, zeus, zeus, {"kills": 11}, 1)
    pro.delete_team_line(game_id, before["pro_team_id"])
    corrections.undo(1, 1)
    assert line(zeus, game_id) == before


# ── The right competition ────────────────────────────────────────────────────

def test_a_game_of_last_year_leaves_this_year_alone(admin, at_once):  # noqa: F811
    game = db.one("""SELECT g.id, x.player_id FROM pro_games g JOIN pro_series s ON s.id = g.series_id
                     JOIN player_games x ON x.game_id = g.id WHERE s.competition_id = 1 LIMIT 1""")
    before = [tuple(row) for row in db.query("SELECT * FROM scores ORDER BY league_id, match_date, fantasy_team_id, slot")]
    send(admin, f"games/{game['id']}/players/{game['player_id']}", kills="50", deaths="0", assists="0", cs="0")
    assert before == [tuple(row) for row in db.query("SELECT * FROM scores ORDER BY league_id, match_date, fantasy_team_id, slot")]
    assert db.one("SELECT COUNT(*) FROM league_log WHERE action = 'result_corrected'")[0] == 0


# ── A season that is over ────────────────────────────────────────────────────

def test_a_season_that_is_opened_again_follows_what_was_corrected_meanwhile(admin, at_once):  # noqa: F811
    """Last year's final day. Nothing moves while the season is over. Opened again it counts, and undoing it too."""
    row = db.one("""SELECT x.game_id, x.player_id, s.match_date, c.points FROM scores c
                    JOIN pro_series s ON s.match_date = c.match_date AND s.competition_id = 1
                    JOIN pro_games g ON g.series_id = s.id JOIN player_games x ON x.game_id = g.id AND x.player_id = c.player_id
                    WHERE c.league_id = 1 ORDER BY s.match_date DESC LIMIT 1""")
    where = (row["player_id"], FINISHED, row["match_date"])
    send(admin, f"games/{row['game_id']}/players/{row['player_id']}", kills="60", deaths="0", assists="0", cs="0")
    assert points(*where) == row["points"]
    leagues.reopen(FINISHED, SITE_ADMIN, "2027-05-14T17:41:00Z")
    jobs.run("league_work")
    assert points(*where) > row["points"] + 50
    history = db.one("SELECT message FROM league_log WHERE league_id = 1 AND action = 'league_reopened'")["message"]
    assert "Results that were put right" in history


def test_a_season_that_is_opened_again_without_corrections(season):
    leagues.reopen(FINISHED, SITE_ADMIN, "2027-05-14T17:41:00Z")
    assert db.query("SELECT * FROM scores_due WHERE league_id = 1") == []
    assert "put right" not in db.one("SELECT message FROM league_log WHERE league_id = 1 AND action = 'league_reopened'")["message"]


# ── The playoffs and the champion ────────────────────────────────────────────

def play_until(set_clock, last_day, month, day):
    """Every match up to this day is played, and the background job looks after the leagues on the day after."""
    rnd = random.Random(5)
    for row in db.query("SELECT * FROM pro_series WHERE competition_id = 2 AND state = 'scheduled' AND match_date <= ?", (last_day,)):
        with db.transaction():
            season_2027._play(row["id"], row["team_a_id"], row["team_b_id"], rnd)
        scoring.queue_day(2, row["match_date"], "2027-05-14T17:40:00Z")
    set_clock(2027, month, day, 1, 0)
    jobs.run("league_work")


def playoff(round_no):
    return db.query("SELECT * FROM matchups WHERE league_id = 2 AND kind = 'playoff' AND round_no = ? ORDER BY id", (round_no,))


def champion():
    return db.one("SELECT champion_team_id FROM leagues WHERE id = 2")[0]


def turn_round(match, first_day):
    """Give a player of the losing side so many kills that this side wins. Returns the id of the correction."""
    loser = ({match["home_team_id"], match["away_team_id"]} - {match["winner_team_id"]}).pop()
    row = db.one("""SELECT x.game_id, x.player_id FROM scores c
                    JOIN pro_series s ON s.match_date = c.match_date AND s.competition_id = 2
                    JOIN pro_games g ON g.series_id = s.id
                    JOIN player_games x ON x.game_id = g.id AND x.player_id = c.player_id
                    WHERE c.league_id = 2 AND c.fantasy_team_id = ? AND c.match_date >= ? ORDER BY g.id LIMIT 1""", (loser, first_day))
    corrections.correct_line(row["game_id"], row["player_id"], row["player_id"], {"kills": 99}, SITE_ADMIN)
    jobs.run("league_work")
    return db.one("SELECT MAX(id) FROM corrections")[0], loser


def test_a_correction_in_the_final_changes_the_champion_and_back(season, set_clock):
    jobs.run("league_work")
    play_until(set_clock, "2027-06-06", 6, 7)
    [final] = playoff(2)
    assert champion() == final["winner_team_id"] is not None
    number, loser = turn_round(final, "2027-05-31")
    assert champion() == loser
    corrections.undo(number, SITE_ADMIN)
    jobs.run("league_work")
    assert champion() == final["winner_team_id"] and [tuple(row) for row in playoff(2)] == [tuple(final)]


def test_a_correction_in_the_semi_final_after_the_final_waits_for_the_commissioner(season, set_clock):
    jobs.run("league_work")
    play_until(set_clock, "2027-06-06", 6, 7)
    [final], semi = playoff(2), playoff(1)[0]
    first = champion()
    number, loser = turn_round(semi, "2027-05-24")
    assert playoff(1)[0]["winner_team_id"] == loser and [tuple(row) for row in playoff(2)] == [tuple(final)] and champion() == first
    assert [seat["should_be"] for seat in matchups.seats_in_doubt(RUNNING)] == [loser]
    corrections.undo(number, SITE_ADMIN)
    jobs.run("league_work")
    assert matchups.seats_in_doubt(RUNNING) == [] and champion() == first


# ── Broken files ─────────────────────────────────────────────────────────────

def test_a_file_that_is_one_endless_line_is_not_read_into_memory(tmp_path):
    path = tmp_path / "endless.csv"
    path.write_bytes(b"x" * (40 * 1024 * 1024))
    tracemalloc.start()
    with pytest.raises(SourceError):
        OracleCsv(str(path)).labels()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 5 * 1024 * 1024


def test_half_a_file_does_not_stay_on_a_full_disk(admin, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "uploads"))
    (tmp_path / "uploads").mkdir()

    def full(self, target, buffer_size=0):
        target.write(b"half")
        raise OSError("No space left on device")
    monkeypatch.setattr("werkzeug.datastructures.FileStorage.save", full)
    with pytest.raises(OSError):
        upload(admin, b"gameid")
    assert list((tmp_path / "uploads").iterdir()) == []


# ── Cut off half way ─────────────────────────────────────────────────────────

def every_row():
    tables = [row["name"] for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")]
    return {table: [tuple(row) for row in db.query(f"SELECT * FROM {table}")] for table in tables}


@pytest.mark.parametrize("step", ["winner", "undo a winner", "undo a line", "player", "open again"])
def test_whatever_breaks_half_way_leaves_nothing_behind(season, monkeypatch, step):
    if step == "undo a winner":
        corrections.correct_winner(GAME, T1, SITE_ADMIN)
    if step == "undo a line":
        corrections.correct_line(GAME, FAKER, FAKER, {"kills": 20}, SITE_ADMIN)
    if step == "open again":
        game = db.one("SELECT g.id FROM pro_games g JOIN pro_series s ON s.id = g.series_id WHERE s.competition_id = 1")["id"]
        one = pro.player_lines(game)[0]["player_id"]
        corrections.correct_line(game, one, one, {"kills": 77}, SITE_ADMIN)
    before = every_row()
    for where in ("services.corrections.add_log", "database.leagues.add_log"):
        monkeypatch.setattr(where, lambda *details: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        {"winner": lambda: corrections.correct_winner(GAME, T1, SITE_ADMIN),
         "undo a winner": lambda: corrections.undo(1, SITE_ADMIN),
         "undo a line": lambda: corrections.undo(1, SITE_ADMIN),
         "player": lambda: corrections.correct_player(2, CHOVY, T1, "Mid", SITE_ADMIN),
         "open again": lambda: leagues.reopen(FINISHED, SITE_ADMIN, "2027-05-14T17:41:00Z")}[step]()
    assert every_row() == before
