"""Do the tables, the 2026 import, rosters, scores, rules and schedules hold together?"""

import os
import random
import re
import sqlite3
import subprocess
import sys
import threading
from datetime import date, timedelta

import pytest

from database import connection as db
from scripts import migrate_2026
from services import rosters, rules, schedule, scoring
from tests.helpers import (
    NOW, SLOTS, fixture, league_tables, make_league, migrate, names, pid, player, pro_team, roster, series,
    swap, tid, trade, unsafe_sql,
)

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MIGRATE_SCRIPT = os.path.join(PROJECT, "scripts", "migrate_2026.py")


def rows(sql, args=()):
    return [tuple(row) for row in db.query(sql, args)]


# ── The 2026 import ──────────────────────────────────────────────────────────

def test_migrates_and_never_touches_the_old_file(old_season):
    before = (old_season / "old.db").read_bytes()
    backup, _ = migrate(old_season, champion="Gank Me Later")
    assert (old_season / "old.db").read_bytes() == before
    old, copy = sqlite3.connect(old_season / "old.db"), sqlite3.connect(backup)
    assert migrate_2026.fingerprint(old) == migrate_2026.fingerprint(copy)
    champion = sqlite3.connect(old_season / "new.db").execute(
        "SELECT f.name FROM leagues l JOIN fantasy_teams f ON f.id = l.champion_team_id").fetchone()[0]
    assert champion == "Gank Me Later"


def test_a_wrong_champion_is_refused_with_the_names_to_choose_from(old_season):
    with pytest.raises(migrate_2026.MigrationError, match="0/10 Powerspike"):
        migrate(old_season, champion="Nobody")
    assert not (old_season / "new.db").exists()


@pytest.mark.parametrize("step", ["copy_users", "copy_scores", "finish", "verify"])
def test_failure_leaves_nothing_behind(old_season, monkeypatch, step):
    def broken(*args):
        raise RuntimeError("power cut")

    with monkeypatch.context() as patch:
        patch.setattr(migrate_2026, step, broken)
        with pytest.raises(RuntimeError):
            migrate(old_season)
    assert list(old_season.glob("new.db*")) == []
    migrate(old_season)                                  # and a second try works


def test_differences_are_noticed(old_season, monkeypatch):
    """The comparison at the end is only worth something if it finds a mistake."""
    real = migrate_2026.copy_trades

    def with_a_mistake(old, new, team, now):
        real(old, new, team, now)
        new.execute("UPDATE scores SET points = points + 1 WHERE rowid = (SELECT MIN(rowid) FROM scores)")

    monkeypatch.setattr(migrate_2026, "copy_trades", with_a_mistake)
    with pytest.raises(migrate_2026.MigrationError, match="season points per team"):
        migrate(old_season)


def test_refuses_to_run_twice(old_season):
    migrate(old_season)
    size = os.path.getsize(old_season / "new.db")
    with pytest.raises(migrate_2026.MigrationError, match="already exists"):
        migrate(old_season)
    assert os.path.getsize(old_season / "new.db") == size


def test_messy_season(old_season):
    """Everything that the old tables allow."""
    old = sqlite3.connect(old_season / "old.db")
    for sql in [
        # A pickup in December.
        "UPDATE fantasy_scores SET player_name = 'Teddy' WHERE fantasy_team_id = 1 AND slot = 'ADC' AND date >= '2026-12-01'",
        # An empty slot.
        "UPDATE fantasy_scores SET player_name = '', points = 0 WHERE fantasy_team_id = 2 AND slot = 'Top' AND date = '2026-11-20'",
        # A double row.
        """INSERT INTO fantasy_scores (date, fantasy_team_id, player_name, slot, points)
           SELECT date, fantasy_team_id, player_name, slot, points FROM fantasy_scores
           WHERE fantasy_team_id = 3 AND slot = 'Mid' AND date = '2026-11-12'""",
        # One player on two rosters.
        """UPDATE draft_picks SET player_id = (SELECT id FROM players WHERE player_name = 'Chovy')
           WHERE fantasy_team_id = 2 AND slot = 'Flex'""",
        "UPDATE draft_picks SET player_id = NULL WHERE fantasy_team_id = 4 AND slot = 'Support'",
        # Results of someone who is not in the players table.
        "DELETE FROM players WHERE player_name = 'Namgung'",
        # A pro team is renamed half way.
        """UPDATE game_results SET team_name = 'Dplus'
           WHERE team_name = 'Dplus Kia' AND date > '2026-12-10' AND player_name <> team_name""",
        "UPDATE game_results SET player_name = 'Dplus', team_name = 'Dplus' WHERE team_name = 'Dplus Kia' AND date > '2026-12-10'",
        "UPDATE game_results SET opponent_name = 'Dplus' WHERE opponent_name = 'Dplus Kia' AND date > '2026-12-10'",
        # A playoff matchup that ended level.
        """UPDATE matchups SET status = 'completed', home_points = 5, away_points = 5
           WHERE id = (SELECT MIN(id) FROM matchups WHERE match_type = 'playoff')""",
    ]:
        assert old.execute(sql).rowcount > 0, sql
    old.commit()
    old.close()

    _, notes = migrate(old_season)
    text = "\n".join(notes)
    assert "Namgung" in text and "added together" in text and "Chovy is on two rosters" in text
    new = sqlite3.connect(old_season / "new.db")
    # Both names are kept. The site admin can merge them later.
    assert new.execute("SELECT COUNT(*) FROM pro_teams WHERE name IN ('Dplus', 'Dplus Kia')").fetchone()[0] == 2
    assert new.execute("SELECT winner_team_id = home_team_id FROM matchups WHERE kind = 'playoff' AND is_final = 1").fetchall() == [(1,)]

    # The drafted man, then Teddy, and at the end the roster names the first one again.
    first, second, third = new.execute("""
        SELECT p.name, r.from_date, r.to_date FROM roster_spots r JOIN players p ON p.id = r.player_id
        WHERE fantasy_team_id = 1 AND slot = 'ADC' ORDER BY from_date""").fetchall()
    assert [first[0], second[0], third[0]] == ["Smash", "Teddy", "Smash"]
    # No matches from Sunday 29 November to Tuesday: the first spell lasts until Teddy's first match.
    assert (first[2], second[1]) == ("2026-12-01", "2026-12-02")
    assert second[2] < third[1] and third[2] is None


@pytest.mark.parametrize("keep", [
    (), ("users", "players", "fantasy_teams", "league_settings", "team_logos")], ids=["nothing", "teams_and_players"])
def test_works_on_an_empty_or_already_reset_database(old_season, keep):
    old = sqlite3.connect(old_season / "old.db")
    tables = old.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'").fetchall()
    for (table,) in tables:
        if table not in keep:
            old.execute(f"DELETE FROM {table}")
    old.commit()
    old.close()
    migrate(old_season, draft_path=None)
    assert (old_season / "new.db").exists()


def test_new_scoring_code_gives_the_same_2026_points(site):
    scores = "SELECT match_date, fantasy_team_id, slot, player_id, pro_team_id, games, points FROM scores WHERE league_id = 1 AND games > 0 ORDER BY 1, 2, 3"
    before = rows(scores)
    db.query("UPDATE leagues SET status = 'active', completed_at = NULL WHERE id = 1")
    for (day,) in rows("SELECT DISTINCT match_date FROM scores WHERE league_id = 1"):
        scoring.score_day(1, day)
    after = rows(scores)
    assert len(before) == len(after) > 500
    for old, new in zip(before, after):
        assert old[:6] == new[:6] and abs(old[6] - new[6]) < 0.011


def test_command_line(old_season):
    def run(*args):
        return subprocess.run([sys.executable, MIGRATE_SCRIPT, *map(str, args)],
                              capture_output=True, text=True, cwd=old_season)

    first = run("old.db", "new.db", "--draft", "draft_state.json")
    assert first.returncode == 0 and "All checks passed" in first.stdout
    again = run("old.db", "new.db")
    assert again.returncode == 1 and "already exists" in again.stderr
    gone = run("nothing.db", "other.db")
    assert gone.returncode == 1 and "No database at" in gone.stderr and "Traceback" not in gone.stderr
    assert (old_season / "backups").is_dir()


# ── The database refuses mistakes ────────────────────────────────────────────

@pytest.mark.parametrize("sql", [
    "INSERT INTO roster_spots (league_id, fantasy_team_id, slot, player_id, role, from_date, how) VALUES (2, 300, 'Mid', 1, 'Mid', '2027-04-05', 'add')",
    "INSERT INTO scores (league_id, match_date, fantasy_team_id, slot, player_id, games, points) VALUES (2, '2027-04-07', 300, 'Mid', 1, 1, 10)",
    "INSERT INTO matchups (league_id, week_no, home_team_id, away_team_id) VALUES (2, 1, 200, 300)",
    "INSERT INTO league_members (league_id, user_id, fantasy_team_id, joined_at) VALUES (2, 6, 300, 'x')",
    "INSERT INTO trades (league_id, from_team_id, to_team_id, offered_at) VALUES (2, 200, 300, 'x')",
    "INSERT INTO waivers (league_id, player_id, dropped_by_team_id, dropped_at, clears_at) VALUES (2, 1, 300, 'x', 'y')",
    "UPDATE leagues SET champion_team_id = 300 WHERE id = 2",
    "INSERT INTO league_invites VALUES ('aaaaaaaaaaaaaaaaaaaaaa', 2, 300, 1, 'x', 1)",
])
def test_a_row_cannot_mix_two_leagues(site, sql):
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        db.query(sql)


def test_trade_items_votes_and_claims_stay_in_their_league(site):
    db.query("INSERT INTO trades (id, league_id, from_team_id, to_team_id, offered_at) VALUES (900, 2, 200, 201, 'x')")
    db.query("""INSERT INTO waivers (id, league_id, player_id, dropped_by_team_id, dropped_at, clears_at)
                VALUES (900, 2, 1, 200, 'x', 'y')""")
    for sql in ("INSERT INTO trade_items VALUES (3, 900, 300, 1, NULL)",
                "INSERT INTO trade_items VALUES (2, 900, 300, 1, NULL)",
                "INSERT INTO trade_votes VALUES (3, 900, 300, 1)",
                """INSERT INTO roster_moves (league_id, fantasy_team_id, kind, add_player_id, waiver_id, status, submitted_at)
                   VALUES (3, 300, 'claim', 1, 900, 'waiting', 'x')"""):
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            db.query(sql)


@pytest.mark.parametrize("sql", [
    "UPDATE scores SET points = 0 WHERE league_id = 1",
    "DELETE FROM scores WHERE league_id = 1",
    "INSERT INTO scores (league_id, match_date, fantasy_team_id, slot, player_id, games, points) VALUES (1, '2027-01-01', 1, 'Mid', 1, 1, 1)",
    "UPDATE matchups SET home_points = 0 WHERE league_id = 1",
    "DELETE FROM matchups WHERE league_id = 1",
    "DELETE FROM roster_spots WHERE league_id = 1",
    "UPDATE league_rules SET rules_json = '{}' WHERE league_id = 1",
    "UPDATE fantasy_weeks SET ends_on = '2030-01-01' WHERE league_id = 1",
    # Two ways round the lock: moving a row in from a running league, and replacing the league itself.
    "UPDATE league_rules SET league_id = 1, applies_from = '2026-01-01' WHERE league_id = 2",
    "UPDATE matchups SET league_id = 1, week_no = 1, home_team_id = 1, away_team_id = 2 WHERE league_id = 2",
    "INSERT OR REPLACE INTO leagues (id, name, season_label, max_teams, created_at) VALUES (1, 'x', 'x', 2, 'x')",
])
def test_finished_league_is_read_only(site, sql):
    db.query("INSERT INTO matchups (league_id, week_no, home_team_id, away_team_id) VALUES (2, 1, 200, 201)")
    with pytest.raises(sqlite3.IntegrityError, match="league is complete"):
        db.query(sql)


def test_other_refusals(site):
    import numpy
    with pytest.raises(sqlite3.IntegrityError, match="overlap"):
        db.query("INSERT INTO fantasy_weeks (league_id, week_no, label, starts_on, ends_on) VALUES (2, 9, 'x', '2027-04-10', '2027-04-20')")
    with pytest.raises(sqlite3.IntegrityError, match="overlap"):
        db.query("UPDATE fantasy_weeks SET ends_on = '2027-04-13' WHERE league_id = 2 AND week_no = 1")
    db.query("UPDATE fantasy_weeks SET starts_on = '2027-04-04' WHERE league_id = 2 AND week_no = 1")
    # A numpy number is refused, not stored as bytes.
    with pytest.raises(sqlite3.IntegrityError):
        db.query("INSERT INTO scores_due (league_id, match_date, added_at) VALUES (?, '2027-04-07', 'x')", (numpy.int64(2),))
    # A league with teams cannot vanish.
    with pytest.raises(sqlite3.IntegrityError):
        db.query("DELETE FROM leagues WHERE id = 2")


# ── Rosters and scores ───────────────────────────────────────────────────────

def test_past_scores_never_change(site):
    roster(2, 200, Mid="Chovy")
    roster(2, 201, Mid="Faker")
    roster(3, 300, Mid="Chovy")
    series("2027-04-07", "Gen.G", "T1", [{"Chovy": (5, 2, 7, 280, 1)}] * 2)

    def points():
        return db.one("SELECT points FROM scores WHERE league_id = 2 AND fantasy_team_id = 200")["points"]

    assert scoring.score_day(2, "2027-04-07") == 1
    assert points() == 79.0                              # 15 - 2 + 10.5 + 14 + 2 = 39.5 a game

    trade(2, 200, "Chovy", 201, "Faker", "2027-04-08")
    scoring.score_day(2, "2027-04-07")
    assert points() == 79.0
    assert names(2, 200, "2027-04-07") == {"Mid": "Chovy"} and names(2, 200, "2027-04-08") == {"Mid": "Faker"}
    assert names(3, 300, "2027-04-08") == {"Mid": "Chovy"}            # the other league did not notice

    # New points per kill start next week and leave this week alone.
    for_two = {"playoffs": {"teams": 2}, "trades": {"veto_votes": 0}}                 # what a league of two can use
    start = rules.change(2, 2, rules.make("Like 2026", scoring={"kill": 10}, **for_two), "2027-04-08", NOW)
    scoring.score_day(2, "2027-04-07")
    assert start == "2027-04-12" and points() == 79.0
    assert rules.for_day(2, "2027-04-11")["scoring"]["kill"] == 3 and rules.for_day(2, "2027-04-12")["scoring"]["kill"] == 10
    assert "scoring.kill 3.0 to 10.0" in db.one("SELECT message FROM league_log WHERE league_id = 2")["message"]

    other_format = rules.make("Like 2026", season={"format": "points"}, playoffs={"teams": 0}, trades={"veto_votes": 0})
    with pytest.raises(rules.RuleError, match="draft"):
        rules.change(2, 2, other_format, "2027-04-08", NOW)


def test_same_player_in_two_leagues_but_one_owner_in_each(site):
    roster(2, 200, Mid="Chovy")
    roster(3, 300, Mid="Chovy")
    with pytest.raises(rosters.MoveError, match="already_owned"):
        roster(2, 201, Mid="Chovy")
    assert names(2, 201, "2027-04-06") == {}


def test_failed_move_changes_nothing_and_people_are_shuffled_to_make_room(site):
    roster(2, 200, Mid="Chovy", Flex="Zeka", Top="Kiin", Jungle="Canyon")
    before = names(2, 200, "2027-04-06")
    with pytest.raises(rosters.MoveError, match="no_slot"):
        swap(2, 200, "Kiin", "Faker", "2027-04-06")
    assert names(2, 200, "2027-04-06") == before
    # A second Top: Zeka has to move from Flex to Mid.
    swap(2, 200, "Chovy", "Doran", "2027-04-06")
    assert names(2, 200, "2027-04-06") == {"Mid": "Zeka", "Flex": "Doran", "Top": "Kiin", "Jungle": "Canyon"}


def test_crash_half_way_through_a_trade_changes_nothing(site, monkeypatch):
    roster(2, 200, Mid="Chovy")
    roster(2, 201, Mid="Faker")
    real = rosters._open_spot

    def power_cut(league_id, team, *rest):
        if team == 201:
            raise RuntimeError("power cut")
        real(league_id, team, *rest)

    with monkeypatch.context() as patch:
        patch.setattr(rosters, "_open_spot", power_cut)
        with pytest.raises(RuntimeError):
            trade(2, 200, "Chovy", 201, "Faker", "2027-04-08")
    assert names(2, 200, "2027-04-09") == {"Mid": "Chovy"} and names(2, 201, "2027-04-09") == {"Mid": "Faker"}


def test_random_moves_never_break_history(site):
    """600 random moves. No double owner and no double slot on any day, and a day that has passed never changes."""
    def picture(day):
        return rows("""SELECT fantasy_team_id, slot, player_id FROM roster_spots
                       WHERE league_id = 2 AND from_date <= ? AND (to_date IS NULL OR to_date >= ?) ORDER BY 1, 2""", (day, day))

    rnd = random.Random(1)
    everybody = [row["player_id"] for row in db.query("SELECT player_id FROM league_players WHERE league_id = 2")]
    day, played, done = date(2027, 4, 5), {}, 0
    for _ in range(600):
        team = rnd.choice((200, 201))
        mine = [row["player_id"] for row in db.query(
            "SELECT player_id FROM roster_now WHERE league_id = 2 AND fantasy_team_id = ? AND player_id IS NOT NULL", (team,))]
        leaving = [("player", rnd.choice(mine))] if mine and rnd.random() < 0.7 else []
        # Once a day has been played, changes count from the next one.
        effective = day + timedelta(days=1) if str(day) in played else day
        try:
            rosters.change(2, SLOTS, {team: (leaving, [("player", rnd.choice(everybody))])}, str(effective), "add")
            done += 1
        except rosters.MoveError:
            pass
        if rnd.random() < 0.3:
            played[str(day)] = picture(str(day))
        if rnd.random() < 0.1 and str(day) in played:
            day += timedelta(days=1)

    assert done > 100 and len(played) > 10
    for day, was in played.items():
        now = picture(day)
        assert now == was
        assert len({(team, slot) for team, slot, _ in now}) == len(now) == len({player_id for *_, player_id in now})


def test_two_people_adding_one_player_at_the_same_moment(site):
    faker = pid("Faker")
    for _ in range(15):
        answers = []

        def add(team):
            try:
                rosters.change(2, SLOTS, {team: ([], [("player", faker)])}, "2027-04-05", "add")
                answers.append(team)
            except rosters.MoveError as error:
                answers.append(str(error))

        threads = [threading.Thread(target=add, args=(team,)) for team in (200, 201)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert "already_owned" in answers and len(answers) == 2 and len(set(answers)) == 2
        db.query("DELETE FROM roster_spots WHERE league_id = 2")


def test_long_series_pay_the_same_when_asked(site):
    make_league(4, (6,), season={"series": "per_series"})                             # league 2 has "every_game"
    game = {"Chovy": (4, 2, 6, 250, 1)}
    series("2027-04-07", "Gen.G", "T1", [game] * 2)
    series("2027-04-08", "Gen.G", "T1", [game] * 3)
    for league_id, team in ((2, 200), (4, 400)):
        roster(league_id, team, Mid="Chovy", Team="Gen.G")
        for day in ("2027-04-07", "2027-04-08"):
            scoring.score_day(league_id, day)

    def mid(league_id, day):
        return db.one("SELECT points FROM scores WHERE league_id = ? AND match_date = ? AND slot = 'Mid'", (league_id, day))["points"]

    assert mid(2, "2027-04-08") == round(mid(2, "2027-04-07") * 1.5, 2)
    assert abs(mid(4, "2027-04-08") - mid(4, "2027-04-07")) < 0.01
    assert scoring.share_of("per_series", 3, 1) == 1     # game 1 of a series in progress is not doubled
    assert scoring.share_of("per_series", 1, 1) == 1 and scoring.share_of("per_series", 5, 5) == 3 / 5


def test_series_bonuses():
    """Worked by hand. Win 5, baron 1, dragon 1, 2-0 pays 2, 3-0 pays 3, a game without a death pays 5 once."""
    weights = {**rules.make("Like 2026")["scoring"], "sweep_bo3": 2}

    def game(win, deaths=3):
        return {"win": win, "barons": 1, "dragons": 2, "deaths": deaths}

    def pay(games, best_of, mode="every_game"):
        won = sum(g["win"] for g in games)
        share = scoring.share_of(mode, best_of, len(games))
        return round(scoring.pro_team_points(games, best_of, weights, share, (won, len(games) - won)), 2)

    assert pay([game(1)] * 3, 5) == 3 * 8 + 3                                         # 3-0
    assert pay([game(1), game(0), game(1), game(1)], 5) == 3 * 8 + 3                  # 3-1: no bonus, 3 for the lost game
    assert pay([game(1)] * 2, 3) == 2 * 8 + 2                                         # 2-0
    assert pay([game(1)] * 2, 5) == 2 * 8                                             # 2-0 half way through a best of 5
    assert pay([game(1, deaths=0)] * 2, 3) == 2 * 8 + 2 + 5                           # two games without a death pay once
    assert pay([game(1), game(0), game(1)], 3, "per_series") == round((8 + 3 + 8) * 2 / 3, 2)


def test_an_unknown_label_waits_for_a_person(site):
    db.query("INSERT INTO competition_sources (source, source_key, last_seen_at) VALUES ('leaguepedia', 'Something new', ?)", (NOW,))
    # Its games cannot be stored, so they cannot score, until somebody says what it is.
    with pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
        db.query("""INSERT INTO pro_series (competition_id, match_date) VALUES (
                        (SELECT competition_id FROM competition_sources WHERE source_key = 'Something new'), '2027-04-07')""")


def test_a_dropped_pro_team_does_not_empty_the_free_agent_list(site):
    roster(2, 200, Mid="Chovy", Team="Gen.G")
    db.query("""INSERT INTO waivers (league_id, pro_team_id, dropped_by_team_id, dropped_at, clears_at)
                VALUES (2, ?, 200, ?, '2027-04-02T10:00:00Z')""", (tid("T1"), NOW))
    free = db.query("""
        SELECT player_id FROM league_players p WHERE league_id = 2
        AND NOT EXISTS (SELECT 1 FROM roster_now r WHERE r.league_id = p.league_id AND r.player_id = p.player_id)
        AND NOT EXISTS (SELECT 1 FROM waivers w WHERE w.league_id = p.league_id AND w.player_id = p.player_id AND w.status = 'open')""")
    assert len(free) == db.one("SELECT COUNT(*) FROM league_players WHERE league_id = 2")[0] - 1


def test_other_seasons_and_other_competitions_do_not_score(site):
    roster(2, 200, Mid="Chovy")
    game = {"Chovy": (9, 0, 9, 300, 1)}
    series("2027-04-07", "Gen.G", "T1", [game], competition=1)                        # not a competition of this league
    assert scoring.score_day(2, "2027-04-07") == 0
    series("2027-06-20", "Gen.G", "T1", [game])                                       # right competition, but no fantasy week
    assert scoring.score_day(2, "2027-06-20") == 0


def test_a_cancelled_match_does_not_score(site):
    """It was played, or part of it, and then struck off: it did not count for the pro teams either."""
    roster(2, 200, Mid="Chovy", Team="Gen.G")
    game = {"Chovy": (4, 2, 6, 250, 1)}
    struck_off = series("2027-04-07", "Gen.G", "T1", [game, game])
    assert scoring.score_day(2, "2027-04-07") == 2
    db.query("UPDATE pro_series SET state = 'cancelled' WHERE id = ?", (struck_off,))
    assert scoring.score_day(2, "2027-04-07") == 0
    assert rows("SELECT * FROM scores WHERE league_id = 2") == []

    series("2027-04-07", "Gen.G", "T1", [game])          # the replay on the same day counts, and only the replay
    assert scoring.score_day(2, "2027-04-07") == 2
    assert {row[0] for row in rows("SELECT games FROM scores WHERE league_id = 2")} == {1}


def test_a_failed_day_is_tried_again_and_reaches_every_league(site, monkeypatch):
    roster(2, 200, Mid="Chovy")
    roster(3, 301, Mid="Chovy")
    series("2027-04-07", "Gen.G", "T1", [{"Chovy": (1, 1, 1, 100, 1)}])
    scoring.queue_day(2, "2027-04-07", NOW)
    with monkeypatch.context() as patch:
        patch.setattr(scoring, "player_points", lambda *args: 1 / 0)
        scoring.score_waiting_days()
    assert ["division" in row["last_error"] for row in db.query("SELECT last_error FROM scores_due")] == [True, True]

    scored = "SELECT league_id, points FROM scores WHERE match_date = '2027-04-07' ORDER BY 1"
    scoring.score_waiting_days()
    first = rows(scored)
    assert not db.query("SELECT * FROM scores_due") and [league_id for league_id, _ in first] == [2, 3]
    scoring.queue_day(2, "2027-04-07", NOW)
    scoring.score_waiting_days()                         # the same day again: the same answer
    assert rows(scored) == first


def test_same_game_from_two_sources_counts_once(site):
    series_id = series("2027-04-07", "Gen.G", "T1", [{"Chovy": (1, 1, 1, 100, 1)}])
    with pytest.raises(sqlite3.IntegrityError):
        db.query("INSERT INTO pro_games (series_id, game_no, source, source_game_id) VALUES (?, 1, 'leaguepedia', 'other')", (series_id,))


def test_a_day_is_the_local_day_a_series_starts(site):
    # Sunday 5pm in Los Angeles is this week, not next. Sunday 11:30pm in Seoul is Sunday, whenever it ends.
    assert rosters.match_date("2027-04-12T00:00:00Z", "America/Los_Angeles") == "2027-04-11"
    assert rosters.match_date("2027-04-11T14:30:00Z", "Asia/Seoul") == "2027-04-11"
    fixture("2027-04-07", hour=8)
    assert rosters.effective_day(2, "2027-04-07T07:59:00Z") == "2027-04-07"
    assert rosters.effective_day(2, "2027-04-07T08:00:00Z") == "2027-04-08"


@pytest.mark.parametrize("starts_at, state", [(None, "finished"), ("2027-04-07T09:00:00Z", "live"), ("2027-04-07T08:00:00Z", "scheduled")],
                         ids=["result without a time", "began early", "its time has come"])
def test_nobody_can_add_a_player_for_a_series_that_has_begun(site, starts_at, state):
    now = "2027-04-07T08:30:00Z"
    roster(2, 200, day="2027-04-06", Mid="Chovy")
    assert rosters.effective_day(2, now) == "2027-04-07"
    db.query("UPDATE pro_series SET starts_at = ?, state = ? WHERE id = ?", (starts_at, state, fixture("2027-04-07")))
    assert rosters.effective_day(2, now) == "2027-04-08"
    # A correction is not back-dated to the draft either.
    rosters.correct(2, SLOTS, {200: ([player("Chovy")], [player("Faker")])}, 2, "wrong man", now)
    assert names(2, 200, "2027-04-07") == {"Mid": "Chovy"} and names(2, 200, "2027-04-08") == {"Mid": "Faker"}


def test_only_a_double_owner_is_called_already_owned(site):
    """Any other refusal of the database is a mistake in the code and must not be hidden."""
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        rosters.change(2, SLOTS, {300: ([], [player("Faker")])}, "2027-04-05", "add")          # a team of league 3
    with pytest.raises(rosters.MoveError, match="not_on_roster"):
        rosters.change(2, SLOTS, {200: ([pro_team("T1")], [])}, "2027-04-05", "add")


# ── The end of the draft ─────────────────────────────────────────────────────

def test_finishing_a_draft_writes_rosters_waiver_order_and_status_together(site, monkeypatch):
    db.query("INSERT INTO drafts (id, league_id) VALUES (50, 2)")
    db.query("UPDATE leagues SET status = 'drafting' WHERE id = 2")
    for seat, (team, name) in enumerate([(200, "Chovy"), (201, "Faker")], 1):
        db.query("INSERT INTO draft_teams (league_id, draft_id, team_id, seat) VALUES (2, 50, ?, ?)", (team, seat))
        db.query("INSERT INTO draft_turns (league_id, draft_id, turn_no, round_no, team_id) VALUES (2, 50, ?, 1, ?)", (seat, team))
        db.query("""INSERT INTO draft_selections (league_id, draft_id, turn_no, team_id, player_id, role, source, made_ms, token)
                    VALUES (2, 50, ?, ?, ?, 'Mid', 'manual', 0, ?)""", (seat, team, pid(name), f"t{seat}"))

    def result():
        status = db.one("SELECT status FROM leagues WHERE id = 2")["status"]
        order = [row["id"] for row in db.query("SELECT id FROM fantasy_teams WHERE league_id = 2 ORDER BY waiver_rank")]
        return names(2, 200, "2027-04-05"), names(2, 201, "2027-04-05"), status, order

    # Cut off half way: nothing.
    before, real = result(), db.query

    def power_cut(sql, args=()):
        if sql.startswith("UPDATE leagues"):
            raise RuntimeError("power cut")
        return real(sql, args)

    with monkeypatch.context() as patch:
        patch.setattr(db, "query", power_cut)
        with pytest.raises(RuntimeError):
            rosters.finish_draft(2, 50, SLOTS, NOW)
    assert result() == before

    rosters.finish_draft(2, 50, SLOTS, NOW)
    assert result() == ({"Mid": "Chovy"}, {"Mid": "Faker"}, "active", [201, 200])     # last to pick claims first


def test_correcting_rosters_after_the_draft(site):
    roster(2, 200, Mid="Chovy")
    fixture("2027-04-07", hour=8)
    correction = {200: ([player("Chovy")], [player("Faker")])}
    with pytest.raises(rosters.MoveError, match="say_why"):
        rosters.correct(2, SLOTS, correction, 2, "  ", NOW)
    # Before the first series: as if it had been drafted that way.
    rosters.correct(2, SLOTS, correction, 2, "Wrong Mid picked", "2027-04-06T10:00:00Z")
    assert names(2, 200, "2027-04-05") == {"Mid": "Faker"}
    # After it has started: an ordinary change from the next day.
    rosters.correct(2, SLOTS, {200: ([player("Faker")], [player("Chovy")])}, 2, "Back again", "2027-04-07T09:00:00Z")
    assert names(2, 200, "2027-04-07") == {"Mid": "Faker"} and names(2, 200, "2027-04-08") == {"Mid": "Chovy"}
    log = [row["message"] for row in db.query("SELECT message FROM league_log WHERE league_id = 2 ORDER BY id")]
    assert log == ["Rosters corrected: Wrong Mid picked", "Rosters corrected: Back again"]


# ── Rules, sizes, schedules ──────────────────────────────────────────────────

def test_presets_are_valid():
    for preset in rules.PRESETS:
        rules.make(preset)


@pytest.mark.parametrize("bad", [
    {"scoring": {"kill": "lots"}},
    {"scoring": {"kils": 3}},
    {"scoring": {"kill": 999}},
    {"scoring": {"kill": float("nan")}},
    {"season": {"format": "points"}},                    # a running table with playoffs
    {"season": {"roster": []}},
    {"season": {"roster": [{"slot": "A"}]}},
    {"season": {"roster": [{"slot": "A", "roles": ["Coach"]}]}},
    {"season": {"roster": [{"slot": "A", "roles": ["Top", "Team"]}]}},
    {"season": {"roster": [{"slot": "A", "roles": ["Top"]}, {"slot": "A", "roles": ["Mid"]}]}},
])
def test_nonsense_rules_are_refused(bad):
    with pytest.raises(rules.RuleError):
        rules.make(**bad)


@pytest.mark.parametrize("pro_teams, preset, most", [
    (10, "Usual", 8), (8, "Usual", 6), (16, "Usual", 13), (10, "International", 10), (18, "Usual", 15)])
def test_biggest_league_that_fits(pro_teams, preset, most):
    pool = {role: pro_teams for role in rules.ROLES + ["Team"]}
    assert rules.biggest_league(pool, rules.make(preset)["season"]["roster"]) == most


@pytest.mark.parametrize("teams", range(2, 14))
@pytest.mark.parametrize("weeks", [1, 3, 7, 10, 13, 15])
def test_any_team_count_gets_a_fair_schedule(teams, weeks):
    fixtures = schedule.fixtures(list(range(teams)), range(1, weeks + 1))
    for week in range(1, weeks + 1):
        busy = [team for number, home, away in fixtures if number == week for team in (home, away)]
        assert len(busy) == len(set(busy)) == teams - teams % 2                       # nobody twice, one bye if odd

    meetings, played = {}, dict.fromkeys(range(teams), 0)
    for _, home, away in fixtures:
        pair = frozenset((home, away))
        meetings[pair] = meetings.get(pair, 0) + 1
        played[home] += 1
        played[away] += 1
    if weeks >= teams:
        assert len(meetings) == teams * (teams - 1) // 2
        assert max(meetings.values()) - min(meetings.values()) <= 1
    assert max(played.values()) - min(played.values()) <= 1


@pytest.mark.parametrize("teams", range(2, 9))
def test_playoffs_finish_with_one_champion(teams):
    matches = {m["id"]: m for m in schedule.bracket([f"seed {i}" for i in range(1, teams + 1)])}
    assert len(matches) == teams - 1                     # everybody but the champion loses once
    champion = None
    for match in sorted(matches.values(), key=lambda m: m["round"]):
        assert match["home"] and match["away"]
        # The better seed always wins.
        seed, winner = min((match["home_seed"], match["home"]), (match["away_seed"], match["away"]))
        if match["next"] is None:
            champion = winner
        else:
            matches[match["next"]][match["side"]] = winner
            matches[match["next"]][match["side"] + "_seed"] = seed
    assert champion == "seed 1"


# ── The check that reads the code ────────────────────────────────────────────

def test_sql_without_a_league_is_found(site):
    tables = league_tables()
    assert {"trades", "scores", "roster_now", "week_points", "matchups", "draft_turns", "draft_selections",
            "draft_queue_items", "draft_events", "scores_due"} <= tables
    for bad in ("SELECT * FROM trades WHERE id = ?",
                "SELECT league_id FROM trades WHERE id = ?",
                "SELECT * FROM trades WHERE id = ? OR league_id = ?",
                "SELECT * FROM trades WHERE league_id = ? OR id = ?",
                "SELECT * FROM draft_queue_items WHERE draft_id = ? AND team_id = ?",
                "UPDATE trades SET league_id = ? WHERE id = ?",
                "DELETE FROM scores"):
        assert unsafe_sql(f"query({bad!r})", tables), bad
    for good in ("SELECT * FROM trades WHERE league_id = ? AND id = ?",
                 "SELECT * FROM trades WHERE league_id = ? AND (from_team_id = ? OR to_team_id = ?)"):
        assert not unsafe_sql(f"query({good!r})", tables), good


@pytest.mark.parametrize("name", ["rules", "rosters", "scoring", "schedule", "weeks", "matchups"])
def test_the_engines_always_name_the_league(site, name):
    with open(os.path.join(PROJECT, "services", f"{name}.py"), encoding="utf-8") as f:
        source = f.read()
    assert unsafe_sql(source, league_tables()) == []


def test_only_rosters_py_writes_rosters():
    writes = re.compile(r"(INSERT INTO|UPDATE|DELETE FROM)\s+roster_spots")
    writers = []
    for folder in ("services", "database", "blueprints", "integrations"):
        for name in os.listdir(os.path.join(PROJECT, folder)):
            if name.endswith(".py"):
                with open(os.path.join(PROJECT, folder, name), encoding="utf-8") as f:
                    if writes.search(f.read()):
                        writers.append(f"{folder}/{name}")
    assert writers == ["services/rosters.py"]
