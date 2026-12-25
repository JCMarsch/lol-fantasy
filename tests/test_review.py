"""One test or more for each point the review of the plan raised. The numbers are those of section 17
of the plan; the draft (point 2) is tested with the draft engine."""

import json
import os
import re
import sqlite3
import subprocess
import sys

import pytest

from database import connection as db
from scripts import migrate_2026
from services import matchups, rosters, rules, scoring, weeks
from tests.helpers import (
    NOW, SLOTS, add_game, fixture, make_league, migrate, names, pid, player, pro_team, roster, series,
    set_rules, swap, tid, trade,
)

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FOR_TWO = {"playoffs": {"teams": 2}, "trades": {"veto_votes": 0}}                     # what a league of two can use


def rows(sql, args=()):
    return [tuple(row) for row in db.query(sql, args)]


# ── 1. Transactions ──────────────────────────────────────────────────────────

def team_name():
    return db.one("SELECT name FROM fantasy_teams WHERE league_id = 2 AND id = 200")["name"]


def rename(name):
    db.query("UPDATE fantasy_teams SET name = ? WHERE league_id = 2 AND id = 200", (name,))


def test_1_a_failed_claim_changes_nothing_and_the_next_one_still_works(site):
    roster(2, 200, Mid="Chovy", Top="Kiin")
    roster(2, 201, Mid="Faker")
    failed = []
    with db.transaction():                               # a claim run: one transaction, claims one by one
        for leaving, arriving in (("Chovy", "Faker"), ("Kiin", "Doran")):
            try:
                swap(2, 200, leaving, arriving, "2027-04-06", how="claim")
            except rosters.MoveError as error:
                failed.append(str(error))
    assert failed == ["already_owned"]
    assert names(2, 200, "2027-04-06") == {"Mid": "Chovy", "Top": "Doran"}


def test_1_two_levels_deep_and_a_full_rollback(site):
    with pytest.raises(ZeroDivisionError):
        with db.transaction():
            rename("a")
            with pytest.raises(KeyError):
                with db.transaction():
                    with db.transaction():
                        rename("b")
                    raise KeyError
            assert team_name() == "a"
            1 / 0
    assert team_name() == "Secret2-0"


def test_1_nothing_is_saved_after_sqlite_itself_gave_up(site):
    """After a full disk, for example, SQLite undoes everything. Somebody who catches that error and
    carries on must not save the second half without the first."""
    before = rows("SELECT id, name FROM fantasy_teams ORDER BY id")
    with pytest.raises(RuntimeError, match="undone"):
        with db.transaction():
            rename("first half")
            with pytest.raises(sqlite3.IntegrityError):
                with db.transaction():
                    db.query("INSERT OR ROLLBACK INTO site_settings (key, value) VALUES ('x', NULL)")
            db.query("UPDATE fantasy_teams SET name = 'second half' WHERE league_id = 2 AND id = 201")
    assert rows("SELECT id, name FROM fantasy_teams ORDER BY id") == before


def test_1_a_reading_block_cannot_write(site):
    """Its changes would be lost without a word, so it refuses them."""
    with db.reading():
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            rename("lost")
        with pytest.raises(RuntimeError, match="lose the changes"):
            with db.transaction():
                rename("lost")
    rename("kept")                                       # and afterwards all is normal again
    assert team_name() == "kept"


def test_1_reads_in_one_block_agree_with_each_other(site):
    with db.reading():
        before = team_name()
        other = sqlite3.connect(os.environ["DATABASE_PATH"])
        other.execute("UPDATE fantasy_teams SET name = 'changed meanwhile' WHERE id = 200")
        other.commit()
        other.close()
        assert team_name() == before
    assert team_name() == "changed meanwhile"


# ── 3 and 4. First start, copies, and awkward old data ───────────────────────

@pytest.mark.parametrize("sql, said", [
    ("INSERT INTO users (username, password_hash, is_admin) VALUES ('ALEXX', 'x', 0), ('alexx', 'y', 0)", "differ only by capitals"),
    ("INSERT INTO league_settings VALUES ('waiver_window_hours', '0')", ""),
    ("INSERT INTO league_settings VALUES ('waiver_window_hours', '24.5')", ""),
    ("INSERT INTO league_settings VALUES ('kill_pts', '25')", ""),
    ("INSERT INTO league_settings VALUES ('clean_sweep_pts', '-1')", ""),
    ("INSERT INTO league_settings VALUES ('kill_pts', 'three')", ""),
    ("UPDATE players SET team_name = '' WHERE id = 1", "no team or role"),
    ("UPDATE fantasy_teams SET team_name = '' WHERE id = 1", "It is now 'Team 1'"),
    ("UPDATE fantasy_teams SET team_name = team_name || '" + "x" * 60 + "'", "It is now"),
    ("UPDATE fantasy_teams SET team_name = 'gank ME later' WHERE id = 1", "It is now 'Gank Me Later-3'"),
    ("INSERT INTO players (player_name, team_name, role) VALUES ('CHOVY', 'Gen.G', 'Mid')", "with different capitals"),
    ("UPDATE game_results SET opponent_name = 'GEN.G' WHERE opponent_name = 'Gen.G'", "with different capitals"),
    # Typed into the old admin page: no opponent and no game.
    ("""INSERT INTO game_results (date, player_name, team_name, kills, deaths, assists, cs, win, game_id)
        VALUES ('2026-11-12', 'Chovy', 'Gen.G', 5, 1, 5, 200, 1, 'typed-by-hand')""",
     "The result of Chovy on 2026-11-12 has no two known teams"),
])
def test_3_awkward_old_data_is_moved_and_mentioned(old_season, sql, said):
    old = sqlite3.connect(old_season / "old.db")
    old.execute(sql)
    old.commit()
    old.close()
    _, notes = migrate(old_season)
    assert said in "\n".join(notes)


def test_3_blank_deaths_in_the_old_data_stay_blank(old_season):
    old = sqlite3.connect(old_season / "old.db")
    old.execute("UPDATE game_results SET deaths = NULL WHERE id = (SELECT MIN(id) FROM game_results WHERE player_name <> team_name)")
    old.commit()
    old.close()
    migrate(old_season)
    new = sqlite3.connect(old_season / "new.db")
    # One player and his team. With 0 instead of a blank, the team would have a deathless game.
    assert new.execute("SELECT COUNT(*) FROM player_games WHERE deaths IS NULL").fetchone()[0] == 1
    assert new.execute("SELECT COUNT(*) FROM team_games WHERE deaths IS NULL").fetchone()[0] == 1


@pytest.mark.parametrize("content, said", [
    (None, "There is no draft file"),
    ('{"picks": [', "is damaged"),
    ("[1, 2]", "is not a draft file"),
    ('{"picks": []}', "No draft picks"),
    ('{"team_order": [1, 99], "picks": [{"pick_num": 0, "team_id": 99, "player": "Chovy", "slot": "Mid"}]}', "does not match"),
    ('{"team_order": [1], "picks": [{"pick_num": 0, "team_id": 1, "player": "Unknown", "slot": "Mid"}]}', "does not match"),
])
def test_3_a_missing_or_wrong_draft_file_is_only_a_note(old_season, content, said):
    draft_file = old_season / "other_draft.json"
    if content is not None:
        draft_file.write_text(content)
    _, notes = migrate(old_season, draft_path=str(draft_file))
    assert said in "\n".join(notes)
    new = sqlite3.connect(old_season / "new.db")
    assert new.execute("SELECT (SELECT COUNT(*) FROM drafts), (SELECT COUNT(*) FROM draft_teams)").fetchone() == (0, 0)


def test_3_two_owners_on_one_day_are_kept_and_the_rule_is_back_afterwards(old_season):
    old = sqlite3.connect(old_season / "old.db")
    old.execute("UPDATE fantasy_scores SET player_name = 'Chovy' WHERE fantasy_team_id = 2 AND slot = 'Flex' AND date = '2026-11-12'")
    old.commit()
    old.close()
    _, notes = migrate(old_season)
    assert "Chovy scored for two teams on 2026-11-12" in "\n".join(notes)
    new = sqlite3.connect(old_season / "new.db")
    assert new.execute("SELECT COUNT(*) FROM sqlite_master WHERE name LIKE 'one_owner_any_day%'").fetchone()[0] == 2


def start(**environment):
    """What happens when the website starts with these settings: (exit code, what it prints)."""
    code = "from database import connection; connection.check_at_start(); print('ok')"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=PROJECT,
                            env={"PATH": os.environ["PATH"], **environment})
    return result.returncode, result.stdout + result.stderr


def test_3_the_start_check_never_migrates_and_speaks_plainly(old_season):
    new, old, broken = str(old_season / "v2.db"), str(old_season / "old.db"), old_season / "broken.db"
    broken.write_bytes(b"not a database at all " * 100)
    for environment, said in (({}, "DATABASE_PATH is not set"),
                              ({"DATABASE_PATH": "/nowhere/x.db"}, "volume attached"),
                              ({"DATABASE_PATH": new}, "There is no database"),
                              ({"DATABASE_PATH": str(broken)}, "cannot be read"),
                              ({"DATABASE_PATH": old}, "still pointing at the 2026 file")):
        code, text = start(**environment)
        assert code == 1 and said in text and "Traceback" not in text
    assert not os.path.exists(new)

    assert start(DATABASE_PATH=new, CREATE_EMPTY_DATABASE="1") == (0, "ok\n")
    assert start(DATABASE_PATH=new) == (0, "ok\n")
    migrate(old_season, "migrated.db")
    assert start(DATABASE_PATH=str(old_season / "migrated.db")) == (0, "ok\n")
    for path in (new, old_season / "migrated.db"):
        assert sqlite3.connect(path).execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_3_a_folder_or_an_empty_file_is_explained(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path))
    with pytest.raises(SystemExit, match="cannot be read as a database"):
        db.check_at_start()
    (tmp_path / "empty.db").write_bytes(b"")
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "empty.db"))
    with pytest.raises(SystemExit, match="There is no database"):
        db.check_at_start()
    monkeypatch.setenv("CREATE_EMPTY_DATABASE", "1")
    db.check_at_start()
    assert db.query("SELECT * FROM leagues") == []


def test_3_a_new_database_has_all_tables_or_none(tmp_path, monkeypatch):
    half = tmp_path / "half.sql"
    half.write_text("PRAGMA user_version = 1; CREATE TABLE a (x); CREATE TABLE a (x);")
    monkeypatch.setattr(db, "SCHEMA", str(half))
    with pytest.raises(sqlite3.OperationalError):
        db.create(str(tmp_path / "new.db"))
    conn = sqlite3.connect(tmp_path / "new.db")
    assert conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0] == 0
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 0         # so the start check refuses the file


def test_3_a_backup_has_the_newest_rows(site, tmp_path):
    writer = sqlite3.connect(os.environ["DATABASE_PATH"])                 # stays open, so its change is still in the -wal file
    writer.execute("UPDATE fantasy_teams SET name = 'newest' WHERE id = 200")
    writer.commit()
    db.backup_to(str(tmp_path / "copy.db"))
    copy = sqlite3.connect(tmp_path / "copy.db")
    assert copy.execute("SELECT name FROM fantasy_teams WHERE id = 200").fetchone()[0] == "newest"
    assert migrate_2026.fingerprint(copy) == migrate_2026.fingerprint(writer)
    writer.close()
    assert not list(tmp_path.glob("*.partial"))


# ── 5 and 11. Weeks and locks ────────────────────────────────────────────────

@pytest.fixture
def season(site):
    """League 2 with weeks built from fixtures: a Wednesday and a Sunday in each of three weeks.
    Returns {day: series id}."""
    db.query("DELETE FROM fantasy_weeks WHERE league_id = 2")
    set_rules(2, rules.make(**FOR_TWO))
    ids = {day: fixture(day) for day in ("2027-04-07", "2027-04-11", "2027-04-14", "2027-04-18", "2027-04-21", "2027-04-25")}
    weeks.refresh(2, NOW)
    return ids


def all_weeks():
    return rows("SELECT * FROM fantasy_weeks WHERE league_id = 2 ORDER BY week_no")


def dates():
    return rows("SELECT starts_on, ends_on FROM fantasy_weeks WHERE league_id = 2 ORDER BY week_no")


def locks():
    return rows("SELECT claims_at, locks_at, unlocks_at FROM fantasy_weeks WHERE league_id = 2 ORDER BY week_no")


def move_series(series_id, day):
    db.query("UPDATE pro_series SET starts_at = ?, match_date = ? WHERE id = ?", (f"{day}T08:00:00Z", day, series_id))


def test_5_weeks_come_from_fixtures_and_refresh_is_repeatable(season):
    assert dates() == [("2027-04-05", "2027-04-11"), ("2027-04-12", "2027-04-18"), ("2027-04-19", "2027-04-25")]
    assert locks()[0] == ("2027-04-06T20:00:00Z", "2027-04-06T22:00:00Z", "2027-04-11T20:00:00Z")
    before = all_weeks()
    weeks.refresh(2, NOW)
    assert all_weeks() == before


def test_5_later_dates_can_arrive_in_mid_season_and_started_weeks_never_move(season):
    now = "2027-04-14T12:00:00Z"
    before = all_weeks()[:2]
    for day in ("2027-04-21", "2027-04-25"):             # week 3 is put back a week
        move_series(season[day], "2027-04-29")
    fixture("2027-07-28")
    weeks.refresh(2, now)
    assert all_weeks()[:2] == before
    assert dates()[2:] == [("2027-04-26", "2027-05-02"), ("2027-07-26", "2027-08-01")]


def test_5_a_typed_week_keeps_its_dates_and_the_weeks_before_it_stay_too(season):
    now = "2027-04-08T12:00:00Z"
    weeks.add(2, "Play-offs", "2027-09-01", "2027-09-12", now)
    before, expected = all_weeks(), [("2027-04-05", "2027-04-11"), ("2027-04-12", "2027-04-18"),
                                     ("2027-04-19", "2027-04-25"), ("2027-09-01", "2027-09-12")]
    weeks.refresh(2, now)
    assert all_weeks() == before and dates() == expected
    fixture("2027-09-04")                                # its matches become known: still the same week
    weeks.refresh(2, now)
    assert dates() == expected
    with pytest.raises(weeks.WeekError, match="Start after that"):
        weeks.add(2, "Too early", "2027-09-05", "2027-09-20", now)


def test_5_new_weeks_go_before_a_typed_week_and_its_matchup_moves_along(season):
    now = "2027-04-08T12:00:00Z"
    weeks.add(2, "Play-offs", "2027-09-01", "2027-09-12", now)
    db.query("INSERT INTO matchups (league_id, week_no, home_team_id, away_team_id) VALUES (2, 4, 200, 201)")
    db.query("INSERT INTO matchups (league_id, week_no, home_team_id, away_team_id) VALUES (2, 2, 201, 200)")
    fixture("2027-05-05")
    fixture("2027-09-14")                                # Tuesday after the play-offs, so that week is cut short
    weeks.refresh(2, now)
    assert rows("SELECT week_no, label, starts_on, ends_on FROM fantasy_weeks WHERE league_id = 2 AND week_no >= 3 ORDER BY 1") == [
        (3, "Week 3", "2027-04-19", "2027-04-25"),
        (4, "Week 4", "2027-05-03", "2027-05-09"),
        (5, "Play-offs", "2027-09-01", "2027-09-12"),
        (6, "Week 6", "2027-09-13", "2027-09-19")]
    assert rows("SELECT week_no, home_team_id FROM matchups WHERE league_id = 2 ORDER BY 1") == [(2, 201), (5, 200)]


def test_5_a_shorter_season_loses_its_last_week_unless_someone_was_to_play_in_it(season):
    db.query("INSERT INTO matchups (league_id, week_no, home_team_id, away_team_id) VALUES (2, 3, 200, 201)")
    db.query("UPDATE pro_series SET state = 'cancelled' WHERE match_date >= '2027-04-19'")
    before = all_weeks()
    with pytest.raises(weeks.WeekError, match="The commissioner has to decide"):
        weeks.refresh(2, NOW)
    assert all_weeks() == before
    db.query("DELETE FROM matchups WHERE league_id = 2")
    weeks.refresh(2, NOW)
    assert len(dates()) == 2


def test_5_an_event_has_one_week_per_stage(site):
    db.query("""INSERT INTO competitions (id, code, year, split, name, region, kind, time_zone)
                VALUES (7, 'Worlds', 2027, 'Main event', 'Worlds', 'International', 'international', 'Asia/Tokyo')""")
    db.query("DELETE FROM fantasy_weeks WHERE league_id = 2")
    db.query("UPDATE league_competitions SET competition_id = 7 WHERE league_id = 2")
    for day, stage in (("2027-10-15", "Swiss"), ("2027-10-23", "Swiss"),
                       ("2027-10-28", "Quarter-finals"), ("2027-10-31", "Quarter-finals")):
        fixture(day, competition=7, stage=stage)
    weeks.refresh(2, NOW)

    labels = "SELECT label, starts_on, ends_on FROM fantasy_weeks WHERE league_id = 2 ORDER BY week_no"
    expected = [("Swiss", "2027-10-15", "2027-10-23"), ("Quarter-finals", "2027-10-28", "2027-10-31")]
    assert rows(labels) == expected
    # A day is added to a stage that is being played: a short extra week, and nothing else moves.
    fixture("2027-10-24", competition=7, stage="Swiss")
    weeks.refresh(2, "2027-10-20T12:00:00Z")
    assert rows(labels) == [expected[0], ("Swiss", "2027-10-24", "2027-10-24"), expected[1]]


def test_11_a_match_moved_after_the_claim_run_gives_the_week_a_new_run(season):
    def run():
        return rows("SELECT claims_at, claims_done_at FROM fantasy_weeks WHERE league_id = 2 AND week_no = 1")[0]

    done, now = "2027-04-06T20:00:05Z", "2027-04-06T21:00:00Z"
    db.query("UPDATE fantasy_weeks SET claims_done_at = ? WHERE league_id = 2 AND week_no = 1", (done,))
    weeks.refresh(2, now)
    assert run() == ("2027-04-06T20:00:00Z", done)       # nothing moved: not a second run
    move_series(season["2027-04-07"], "2027-04-09")
    weeks.refresh(2, now)
    assert run() == ("2027-04-08T20:00:00Z", None)


def test_11_a_lock_change_moves_the_stored_locks_or_saves_nothing(season):
    now = "2027-04-08T00:00:00Z"
    first_week = locks()[0]
    rules.change(2, 2, rules.make(lock={"hours_before": 30}, **FOR_TWO), "2027-04-08", now)
    # This week has locked already. The next one follows the new rule.
    assert locks()[0] == first_week and locks()[1][1] == "2027-04-13T02:00:00Z"

    before = locks(), rows("SELECT * FROM league_rules WHERE league_id = 2"), rows("SELECT * FROM league_log WHERE league_id = 2")
    with pytest.raises(rules.RuleError, match="Use fewer hours"):
        rules.change(2, 2, rules.make(lock={"hours_before": 72, "hours_after": 48}, **FOR_TWO), "2027-04-08", now)
    assert before == (locks(), rows("SELECT * FROM league_rules WHERE league_id = 2"), rows("SELECT * FROM league_log WHERE league_id = 2"))
    # What the form shows: the hours rosters are open before week 2.
    assert weeks.set_locks(2, now)[0] == ("Week 2", 28.0)


def test_11_the_database_refuses_overlapping_locks_and_a_moved_match_cannot_cause_them(season):
    with pytest.raises(sqlite3.IntegrityError, match="locks overlap"):
        db.query("UPDATE fantasy_weeks SET unlocks_at = '2027-04-15T00:00:00Z' WHERE league_id = 2 AND week_no = 1")
    # A late Sunday series, then one on Monday.
    db.query("UPDATE pro_series SET starts_at = '2027-04-11T23:00:00Z' WHERE id = ?", (season["2027-04-11"],))
    fixture("2027-04-12", hour=9)
    weeks.refresh(2, NOW)
    first, second = locks()[:2]
    assert first[2] <= second[0] < second[1]
    assert dates()[1][0] == "2027-04-12"


# ── 6. Missing statistics, and closing a week ────────────────────────────────

def score():
    """Score 7 April in league 2. Returns {slot: (games, points, is it partial)}."""
    scoring.score_day(2, "2027-04-07")
    return {row["slot"]: (row["games"], row["points"], row["is_partial"])
            for row in db.query("SELECT * FROM scores WHERE league_id = 2 AND match_date = '2027-04-07'")}


@pytest.fixture
def two_one(site):
    """Gen.G win 2-1. A series pays the same as a 2-0, and a 2-0 pays 3 extra. Returns the series id."""
    set_rules(2, rules.make(scoring={"sweep_bo3": 3}))
    roster(2, 200, Mid="Chovy", Team="Gen.G")
    return series("2027-04-07", "Gen.G", "T1", [{"Chovy": (4, 2, 6, 250, win)} for win in (1, 0, 1)])


def test_6_a_blank_statistic_scores_the_rest_and_says_partial(two_one):
    full = score()
    assert full["Mid"][2] == 0
    db.query("UPDATE player_games SET cs = NULL WHERE game_id = (SELECT id FROM pro_games WHERE series_id = ? AND game_no = 1)", (two_one,))
    now = score()
    assert now["Team"] == full["Team"]
    assert (now["Mid"][0], now["Mid"][2]) == (3, 1)
    assert now["Mid"][1] == pytest.approx(full["Mid"][1] - 12.5 * 2 / 3, abs=0.011)   # 250 CS are 12.5 points
    assert db.one("SELECT is_partial FROM week_points WHERE league_id = 2 AND week_no = 1")["is_partial"] == 1


def test_6_a_lost_game_that_never_arrived_does_not_turn_a_2_1_into_a_sweep(two_one):
    full = score()
    db.query("DELETE FROM pro_games WHERE series_id = ? AND game_no = 2", (two_one,))
    now = score()
    assert now["Team"][1] < full["Team"][1] and now["Team"][2] == 1       # two wins at two thirds, and no bonus


def test_6_blank_deaths_do_not_earn_the_deathless_bonus(two_one):
    full = score()
    db.query("UPDATE team_games SET deaths = NULL")
    now = score()
    assert now["Team"][:2] == full["Team"][:2] and now["Team"][2] == 1


def test_6_a_week_waits_and_the_commissioner_can_close_it_anyway(site):
    now = "2027-04-13T00:00:00Z"
    roster(2, 200, Mid="Chovy")
    roster(2, 201, Mid="Faker")
    db.query("INSERT INTO matchups (league_id, week_no, home_team_id, away_team_id) VALUES (2, 1, 200, 201)")
    series_id = series("2027-04-07", "Gen.G", "T1", [{"Chovy": (4, 2, 6, 250, 1)}] * 2)
    db.query("UPDATE pro_series SET wins_b = 1 WHERE id = ?", (series_id,))           # it was 2-1, one game is missing

    def score_and_close():
        scoring.queue_day(2, "2027-04-07", now)
        scoring.score_waiting_days()
        weeks.close_due(2, now)

    def result():
        return rows("SELECT home_points, winner_team_id, is_final FROM matchups WHERE league_id = 2")[0]

    score_and_close()
    assert "2 of 3 games" in weeks.missing(2, 1)[0] and result() == (None, None, 0)
    with pytest.raises(weeks.WeekError, match="not over yet"):
        weeks.close(2, 2, now, user_id=2)
    with pytest.raises(weeks.WeekError, match="no such week"):
        weeks.close(2, 99, now, user_id=2)

    assert weeks.close(2, 1, now, user_id=2) is True
    assert weeks.close(2, 1, now, user_id=2) is False                                 # a second click does nothing
    assert "2 of 3 games" in db.one("SELECT message FROM league_log WHERE league_id = 2")["message"]
    points, winner, is_final = result()
    assert (winner, is_final) == (200, 1)
    # The missing game arrives after all, and still counts.
    add_game(series_id, 3, "Gen.G", {"Chovy": (0, 1, 1, 200, 0)})
    score_and_close()
    assert result()[0] == points + 10.5


def test_6_a_complete_week_closes_by_itself_once(site):
    now = "2027-04-13T00:00:00Z"
    roster(2, 200, Mid="Chovy")
    series("2027-04-07", "Gen.G", "T1", [{"Chovy": (4, 2, 6, 250, 1)}] * 2)

    def closed_at():
        return db.one("SELECT finalised_at FROM fantasy_weeks WHERE league_id = 2 AND week_no = 1")["finalised_at"]

    scoring.queue_day(2, "2027-04-07", now)
    weeks.close_due(2, now)
    assert closed_at() is None and "still has to be scored" in weeks.missing(2, 1)[0]
    scoring.score_waiting_days()
    weeks.close_due(2, now)
    assert closed_at() == now
    after = all_weeks()
    weeks.close_due(2, "2027-04-13T01:00:00Z")
    assert all_weeks() == after


def test_6_a_level_matchup_is_a_draw_but_in_the_playoffs_the_better_seed_wins(site):
    db.query("INSERT INTO matchups (league_id, week_no, home_team_id, away_team_id) VALUES (2, 1, 200, 201)")
    db.query("""INSERT INTO matchups (league_id, week_no, kind, home_team_id, away_team_id, home_seed, away_seed)
                VALUES (2, 1, 'playoff', 200, 201, 2, 1)""")
    db.query("UPDATE fantasy_weeks SET finalised_at = ? WHERE league_id = 2 AND week_no = 1", (NOW,))
    matchups.write_results(2, "2027-04-07")
    assert rows("SELECT kind, winner_team_id, is_final FROM matchups WHERE league_id = 2 ORDER BY id") == [
        ("regular", None, 1), ("playoff", 201, 1)]


def test_6_the_word_for_a_week():
    week = {"finalised_at": None, "ends_on": "2027-04-11", "locks_at": "2027-04-06T22:00:00Z"}
    first = "2027-04-07T08:00:00Z"
    assert weeks.state(week, "2027-04-06T21:00:00Z", "2027-04-06", first) == "open"
    assert weeks.state(week, "2027-04-06T22:00:00Z", "2027-04-07", first) == "locked"
    assert weeks.state(week, "2027-04-07T08:00:00Z", "2027-04-07", first) == "in play"
    assert weeks.state(week, "2027-04-12T00:00:00Z", "2027-04-12", first) == "provisional"
    assert weeks.state({**week, "finalised_at": "x"}, "2027-04-12T00:00:00Z", "2027-04-12", first) == "final"


# ── 7 and 8. Who is in the pool ──────────────────────────────────────────────

def test_7_a_benched_player_keeps_his_role_and_can_be_traded(site):
    roster(2, 200, Top="Kiin", Flex="Doran")
    db.query("UPDATE competition_players SET active = 0 WHERE player_id = ?", (pid("Kiin"),))
    with pytest.raises(rosters.MoveError, match="no_slot"):
        rosters.change(2, SLOTS, {200: ([], [player("Zeus")])}, "2027-04-06", "add")
    swap(2, 200, "Doran", "Chovy", "2027-04-06")
    assert sorted(names(2, 200, "2027-04-06").values()) == ["Chovy", "Kiin"]

    roster(2, 201, Mid="Faker")
    trade(2, 200, "Kiin", 201, "Faker", "2027-04-07")
    assert names(2, 201, "2027-04-07") == {"Top": "Kiin"}
    assert set(names(2, 200, "2027-04-07")) == {"Mid", "Flex"}


def test_7_free_agents_come_from_the_split_being_played(site):
    def is_free(name):
        return bool(db.query("SELECT 1 FROM league_players WHERE league_id = 2 AND player_id = ?", (pid(name),)))

    db.query("""INSERT INTO competitions (id, code, year, split, name, region, time_zone)
                VALUES (5, 'LCK', 2027, 'Rounds 3-5', 'x', 'Korea', 'Asia/Seoul')""")
    db.query("INSERT INTO competition_teams (competition_id, pro_team_id) SELECT 5, pro_team_id FROM competition_teams WHERE competition_id = 2")
    db.query("""INSERT INTO competition_players (competition_id, player_id, pro_team_id, role)
                SELECT 5, player_id, pro_team_id, role FROM competition_players WHERE competition_id = 2 AND player_id <> ?""", (pid("Kiin"),))
    db.query("INSERT INTO league_competitions (league_id, competition_id, position, in_pool) VALUES (2, 5, 2, 0)")
    assert is_free("Kiin") and is_free("Faker")
    db.query("UPDATE league_competitions SET in_pool = (competition_id = 5) WHERE league_id = 2")
    assert not is_free("Kiin") and is_free("Faker")


def test_8_knocked_out_teams_leave_the_pool_but_not_the_rosters(site):
    roster(2, 200, Mid="Chovy", Team="Gen.G")
    db.query("UPDATE competition_teams SET out_since = '2027-04-06' WHERE competition_id = 2 AND pro_team_id = ?", (tid("Gen.G"),))
    for league_id, team, item in ((2, 201, player("Kiin")), (3, 300, pro_team("Gen.G"))):
        with pytest.raises(rosters.MoveError, match="not_available"):
            rosters.change(league_id, SLOTS, {team: ([], [item])}, "2027-04-06", "add")
    rosters.change(2, SLOTS, {200: ([], [player("Faker")])}, "2027-04-07", "add")
    assert names(2, 200, "2027-04-07")["Mid"] == "Chovy"


# ── 9. One broken league ─────────────────────────────────────────────────────

def test_9_a_broken_league_does_not_hold_up_the_others(site):
    roster(2, 200, Mid="Chovy")
    roster(3, 300, Mid="Chovy")
    series("2027-04-07", "Gen.G", "T1", [{"Chovy": (1, 1, 1, 100, 1)}] * 2)
    db.query("DELETE FROM league_rules WHERE league_id = 2")
    scoring.queue_day(2, "2027-04-07", NOW)
    scoring.score_waiting_days()
    assert rows("SELECT league_id FROM scores WHERE match_date = '2027-04-07'") == [(3,)]
    waiting = db.query("SELECT * FROM scores_due")
    assert [row["league_id"] for row in waiting] == [2] and waiting[0]["last_error"]

    set_rules(2, rules.make())
    scoring.score_waiting_days()
    assert not db.query("SELECT * FROM scores_due")


# ── 10 and 12. Rules that clash, and how many managers ───────────────────────

@pytest.mark.parametrize("teams, change, field", [
    (None, {"lock": {"mode": "day"}}, "waivers.mode"),
    (None, {"draft": {"pick_seconds": 5}}, "draft.pick_seconds"),
    (None, {"waivers": {"timing": "weekly"}}, "waivers.timing"),
    (6, {"trades": {"veto_votes": 30}}, "trades.veto_votes"),
    (6, {"trades": {"veto_votes": 5}}, "trades.veto_votes"),
    (5, {"playoffs": {"teams": 8}}, "playoffs.teams"),
])
def test_10_settings_that_clash_are_refused(teams, change, field):
    with pytest.raises(rules.RuleError) as error:
        rules.check(rules.make(**change), teams=teams)
    assert list(error.value.problems) == [field]


@pytest.mark.parametrize("value, sentence", [("abc", "must be a whole number"), (None, "must be a whole number"),
                                             ("3.5", "must be a whole number"), ("inf", "must be a whole number"),
                                             (99, "must be between 0 and 72")])
def test_10_a_wrong_number_is_explained_in_plain_words(value, sentence):
    with pytest.raises(rules.RuleError) as error:
        rules.make(lock={"hours_before": value})
    assert error.value.problems == {"lock.hours_before": sentence}


def test_10_changing_one_set_of_rules_does_not_change_the_defaults():
    before = json.dumps(rules.make())
    mine = rules.make()
    mine["season"]["roster"][0]["roles"].append("Mid")
    mine["season"]["roster"].pop()
    assert json.dumps(rules.make()) == before


def test_10_no_clock_and_hidden_settings(site):
    no_clock = rules.make(draft={"pick_seconds": 0})
    assert rules.pick_seconds(no_clock) is None
    db.query("INSERT INTO drafts (league_id, pick_seconds) VALUES (2, ?)", (rules.pick_seconds(no_clock),))

    cup, usual = rules.visible(rules.make("Cup")), rules.visible(rules.make())
    for name in ("trades.veto_votes", "playoffs.teams", "waivers.hours", "waivers.hours_before_lock"):
        assert name not in cup
    assert "waivers.hours_before_lock" in usual and "waivers.hours" not in usual
    assert not any("quiet" in name for name in usual)


def test_12_shapes_for_each_size():
    pool = {role: 10 for role in rules.ROLES + ["Team"]}
    assert len(rules.shapes_that_fit(pool, 8)) == 5
    assert "Full (5 roles, Flex, pro team)" not in rules.shapes_that_fit(pool, 9)
    assert "Five roles" in rules.shapes_that_fit(pool, 10)
    assert rules.shapes_that_fit(pool, 12) == {"Any four players": 2, "Any three players": 14}
    assert rules.shapes_that_fit(pool, 17) == {}


def test_12_a_bye_does_not_cost_you_the_table(site):
    make_league(5, (2, 3, 4))
    set_rules(5, rules.make())
    for week, home, away, home_points, away_points in (
            (1, 500, 501, 50, 40), (2, 500, 502, 50, 45), (3, 501, 502, 60, 50), (4, 501, 502, 70, 50)):
        db.query("""INSERT INTO matchups (league_id, week_no, home_team_id, away_team_id, home_points, away_points, winner_team_id, is_final)
                    VALUES (5, ?, ?, ?, ?, ?, ?, 1)""", (week, home, away, home_points, away_points, home))
    table = matchups.standings(5)
    assert [team["team_id"] for team in table] == [500, 501, 502]                     # 2 wins from 2 beat 2 from 3
    assert [(team["won"], team["lost"], team["win_share"]) for team in table] == [(2, 0, 1), (2, 1, 0.6667), (0, 3, 0)]


def test_12_a_running_table_goes_by_points(site):
    set_rules(2, rules.make("Cup"))
    roster(2, 201, Mid="Chovy")
    series("2027-04-07", "Gen.G", "T1", [{"Chovy": (4, 2, 6, 250, 1)}])
    scoring.score_day(2, "2027-04-07")
    table = matchups.standings(2)
    assert [team["team_id"] for team in table] == [201, 200] and table[0]["points"] > 0 == table[1]["points"]


# ── 13 and 14. What the database promises ────────────────────────────────────

def test_14_nobody_shares_a_player_on_any_day(site):
    roster(2, 200, Mid="Chovy")
    rosters.change(2, SLOTS, {200: ([player("Chovy")], [])}, "2027-04-08", "claim")   # 200 has him up to and including the 7th
    with pytest.raises(rosters.MoveError, match="already_owned"):
        rosters.change(2, SLOTS, {201: ([], [player("Chovy")])}, "2027-04-07", "add")
    rosters.change(2, SLOTS, {201: ([], [player("Chovy")])}, "2027-04-08", "add")


# Tables that stay open in a finished league, on purpose: someone may need to be let in to see last
# year, and the rest are messages and work lists.
OPEN_TABLES = {"league_members", "league_invites", "league_log", "notifications", "job_runs", "scores_due",
               "draft_queue_items", "draft_events"}


def test_14_every_league_table_is_locked_when_the_season_is_finished(site):
    """A new table with a league_id must get its three triggers, or go in OPEN_TABLES with a reason."""
    tables = {name for name, sql in rows("SELECT name, sql FROM sqlite_master WHERE type = 'table'") if re.search(r"\bleague_id\b", sql)}
    triggers = {name for (name,) in rows("SELECT name FROM sqlite_master WHERE type = 'trigger'")}
    for table in tables - OPEN_TABLES - {"leagues"}:     # leagues has its own
        assert {f"done_{table}_i", f"done_{table}_u", f"done_{table}_d"} <= triggers, table


@pytest.mark.parametrize("sql", [
    "UPDATE fantasy_teams SET name = 'zz' WHERE league_id = 1",
    "UPDATE leagues SET champion_team_id = 2 WHERE id = 1",
    "DELETE FROM leagues WHERE id = 1",
    "DELETE FROM trade_items WHERE league_id = 1",
    "DELETE FROM roster_moves WHERE league_id = 1",
    "DELETE FROM drafts WHERE league_id = 1",
    "DELETE FROM draft_selections WHERE league_id = 1",
    "DELETE FROM waivers WHERE league_id = 1",
])
def test_14_the_finished_season_is_closed(site, sql):
    with pytest.raises(sqlite3.IntegrityError):
        db.query(sql)


def test_14_a_mistake_in_a_finished_season_can_be_fixed_on_purpose(site):
    db.query("UPDATE pro_series SET stage = stage")      # shared data stays editable
    db.query("UPDATE leagues SET status = 'active', completed_at = NULL WHERE id = 1")
    db.query("UPDATE leagues SET champion_team_id = 2, status = 'complete', completed_at = 'x' WHERE id = 1")
