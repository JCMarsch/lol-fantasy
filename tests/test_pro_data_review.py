"""Faults found while reviewing the pro data import, each kept as a test.

The pretend Leaguepedia and the ready-made competitions come from test_pro_data.py.
"""

import copy
import json
import threading
from pathlib import Path

import pytest

from database import connection as db
from database import pro
from integrations import base, leaguepedia
from integrations.leaguepedia import Leaguepedia
from integrations.lolesports import Lolesports
from integrations.oracle_csv import OracleCsv
from services import competitions, ingest, scoring
from tests import helpers
from tests.test_pro_data import (PAGE, Answer, count, empty, event, everything, game_rows, imported,  # noqa: F401
                                 lck, lec, line, name_everything, points, riot, team_line, two_leagues, upload, wiki,
                                 wiki_week_as_file, write_csv)

CHANGES = ("new_series", "changed_series", "new_games", "changed_games", "pool_changes")


def nothing_changed(report):
    return [report[name] for name in CHANGES] == [0] * 5 and report["days"] == []


def lines_per_game():
    return {row["n"] for row in db.query("SELECT COUNT(*) AS n FROM player_games GROUP BY game_id")}


def team_lines_per_game():
    return {row["n"] for row in db.query("SELECT COUNT(*) AS n FROM team_games GROUP BY game_id")}


def renumber(wiki, new_numbers):
    """The wiki numbers matches by their place in the list. {1: 2, 2: 1} swaps the first two."""
    for table in ("MatchSchedule", "ScoreboardGames", "ScoreboardPlayers"):
        for row in wiki.tables[table]:
            for old, new in new_numbers.items():
                before, after = f"{PAGE}_Week 1_{old}", f"{PAGE}_Week 1_{new}"
                match_id = row.get("MatchId") or row["GameId"].rsplit("_", 1)[0]
                if match_id == before:
                    if "MatchId" in row:
                        row["MatchId"] = after
                    if "GameId" in row:
                        row["GameId"] = after + row["GameId"][len(before):]
                    break


def result_of(team_a, team_b, day):
    row = db.one("SELECT * FROM pro_series WHERE match_date = ? AND team_a_id IN (?, ?) AND team_b_id IN (?, ?)",
                 (day, helpers.tid(team_a), helpers.tid(team_b), helpers.tid(team_a), helpers.tid(team_b)))
    return dict(row)


# ── A match that changes its number, its day or its teams at the source ──────

def test_two_matches_that_swap_numbers_keep_their_own_games(imported, wiki):
    """Leaguepedia's ids are places in a list, so an edit there can give one match the id of another."""
    zeus, series = dict(line("Zeus")), [tuple(row) for row in db.query("SELECT * FROM pro_series ORDER BY id")]
    renumber(wiki, {1: 2, 2: 1})
    ingest.run(imported, Leaguepedia())

    assert lines_per_game() == {10} and team_lines_per_game() == {2} and count("pro_games") == 21
    assert dict(line("Zeus")) == zeus
    assert [tuple(row) for row in db.query("SELECT * FROM pro_series ORDER BY id")] == series
    assert nothing_changed(ingest.run(imported, Leaguepedia()))
    assert db.one("SELECT source_game_id FROM pro_games WHERE id = ?", (zeus["game_id"],))["source_game_id"] == \
        f"{PAGE}_Week 1_2_1"


def test_numbers_and_a_day_that_change_between_two_jobs(imported, wiki):
    """The schedule job sees the new numbers first, without games. Then a day changes as well."""
    renumber(wiki, {1: 2, 2: 3, 3: 1})
    ingest.schedule(imported, Leaguepedia())
    wiki.match(2)["DateTime UTC"] = "2026-04-04 03:00:00"                # Zeus' match, on 1 April before
    ingest.run(imported, Leaguepedia())
    assert (count("pro_series"), count("pro_games"), lines_per_game()) == (10, 21, {10})
    assert line("Zeus", day="2026-04-04")["kills"] == 4
    assert nothing_changed(ingest.run(imported, Leaguepedia()))


def test_a_match_put_in_front_of_the_others_does_not_take_their_games(imported, wiki):
    """Match 1 becomes match 11 and a new, played match gets number 1."""
    zeus = dict(line("Zeus"))
    first_match = copy.deepcopy(wiki.match(2))
    games = copy.deepcopy([r for r in wiki.tables["ScoreboardGames"] if r["MatchId"].endswith("_2")])
    players = copy.deepcopy([r for r in wiki.tables["ScoreboardPlayers"] if r["GameId"].startswith(f"{PAGE}_Week 1_2_")])
    renumber(wiki, {1: 11})
    first_match.update({"MatchId": f"{PAGE}_Week 1_1", "DateTime UTC": "2026-03-31 10:00:00"})
    for row in games + players:
        row["GameId"] = row["GameId"].replace("Week 1_2_", "Week 1_1_")
        if "MatchId" in row:
            row["MatchId"] = f"{PAGE}_Week 1_1"
    wiki.tables["MatchSchedule"].append(first_match)
    wiki.tables["ScoreboardGames"] += games
    wiki.tables["ScoreboardPlayers"] += players

    report = ingest.run(imported, Leaguepedia())
    assert (report["new_series"], report["new_games"], report["problems"]) == (1, 2, [])
    assert dict(line("Zeus")) == zeus
    assert lines_per_game() == {10} and team_lines_per_game() == {2}
    assert nothing_changed(ingest.run(imported, Leaguepedia()))


@pytest.mark.parametrize("fixtures_first", [False, True])
def test_a_team_matched_to_the_wrong_name_leaves_nothing_behind_once_put_right(lck, wiki, fixtures_first):
    """The admin matched HANJIN BRION to another team, imported, and then put it right."""
    name_everything(lck)
    wrong = competitions.new_team("legacy", "Somebody else")
    right = helpers.tid("HANJIN BRION")
    competitions.map_team("leaguepedia", "HANJIN BRION", wrong)
    ingest.run(lck, Leaguepedia())
    assert team_line("Somebody else") is not None

    competitions.map_team("leaguepedia", "HANJIN BRION", right)
    if fixtures_first:                                   # the schedule job comes round before the results job
        assert ingest.schedule(lck, Leaguepedia())["new_series"] == 0
    ingest.run(lck, Leaguepedia())
    assert count("pro_series") == 10 and count("pro_games") == 21
    assert team_line("Somebody else") is None and team_line("HANJIN BRION") is not None
    assert lines_per_game() == {10} and team_lines_per_game() == {2}
    assert nothing_changed(ingest.run(lck, Leaguepedia()))


def test_the_wrong_opponent_and_its_players_go_when_the_source_puts_it_right(imported, wiki):
    """Match 1 was entered with the wrong opponent: it was T1, with T1's players."""
    t1 = {row["IngameRole"]: row["Link"] for row in wiki.rows("ScoreboardPlayers", GameId=f"{PAGE}_Week 1_2_1", Team="T1")}
    wiki.match(1)["Team2"] = "T1"
    for number in (1, 2):
        [game] = wiki.rows("ScoreboardGames", GameId=f"{PAGE}_Week 1_1_{number}")
        for side in ("Team1", "Team2"):
            game[side] = "T1" if game[side] == "HANJIN BRION" else game[side]
        for row in wiki.rows("ScoreboardPlayers", GameId=game["GameId"], Team="HANJIN BRION"):
            row.update(Team="T1", Link=t1[row["IngameRole"]])
    report = ingest.run(imported, Leaguepedia())
    assert (report["new_series"], report["changed_games"], report["days"]) == (0, 2, ["2026-04-01"])
    assert lines_per_game() == {10} and team_lines_per_game() == {2} and team_line("HANJIN BRION") is None
    assert nothing_changed(ingest.run(imported, Leaguepedia()))


def test_a_played_match_whose_day_is_put_right_is_not_stored_twice(imported, wiki):
    """By the schedule job, which does not fetch the games and so cannot recognise it by them."""
    two_leagues(imported)
    before = result_of("Hanwha Life Esports", "HANJIN BRION", "2026-04-01")
    wiki.match(1)["DateTime UTC"] = "2026-04-03 06:00:00"
    report = ingest.schedule(imported, Leaguepedia())
    assert report["new_series"] == 0 and count("pro_series") == 10
    after = pro.series(before["id"])
    assert (after["match_date"], after["games"]) == ("2026-04-03", 2)
    assert report["days"] == ["2026-04-01", "2026-04-03"]


def test_a_second_meeting_soon_after_the_first_is_a_new_match(imported, wiki):
    """Upper final and grand final a few days apart: the played one must not be moved."""
    again = {**wiki.match(1), "MatchId": f"{PAGE}_Week 1_11", "DateTime UTC": "2026-04-05 04:00:00"}
    wiki.tables["MatchSchedule"].append(again)
    assert ingest.schedule(imported, Leaguepedia())["new_series"] == 1
    assert result_of("Hanwha Life Esports", "HANJIN BRION", "2026-04-01")["state"] == "finished"


# ── Who won ──────────────────────────────────────────────────────────────────

def test_a_winner_that_is_neither_team_is_not_two_losers(lck, wiki):
    name_everything(lck)
    wiki.rows("ScoreboardGames", GameId=f"{PAGE}_Week 1_1_1")[0]["WinTeam"] = "HLE"
    report = ingest.run(lck, Leaguepedia())
    assert team_line("Hanwha Life Esports") is None and report["new_games"] == 20
    assert any("Week 1_1_1" in text and "winner" in text for text in report["problems"])


@pytest.mark.parametrize("position, result", [("team", 1), ("mid", 1)])
def test_a_file_that_names_two_winners_is_not_believed(lec, tmp_path, position, result):
    rows = game_rows("A1", 1, "2027-01-16 17:00:00", "G2", "Fnatic")
    [wrong] = [row for row in rows if row["teamname"] == "Fnatic" and row["position"] == position]
    wrong["result"] = result
    competitions.map_label("oracle", "LEC|2027|Winter", lec)
    [report] = upload(write_csv(tmp_path / "f.csv", rows))
    assert count("pro_games") == 0 and any("winner" in text for text in report["problems"])


# ── Incomplete and odd rows are said out loud ────────────────────────────────

def test_a_game_with_a_missing_player_is_reported(imported, wiki):
    wiki.line("Week 1_1_1", "Zeus")["Link"] = ""
    report = ingest.run(imported, Leaguepedia())
    assert any("Week 1_1_1" in text and "9 players" in text for text in report["problems"])
    assert line("Zeus")["kills"] == 4                    # half a list takes nobody away


def test_a_player_without_a_team_is_reported(lck, wiki):
    name_everything(lck)
    wiki.line("Week 1_1_1", "Zeus")["Team"] = ""
    report = ingest.run(lck, Leaguepedia())
    assert report["new_games"] == 20
    assert any("Week 1_1_1" in text for text in report["problems"])


@pytest.mark.parametrize("length", ["nan", "inf", "-5", "1e400"])
def test_an_odd_length_is_left_blank(imported, wiki, length):
    wiki.rows("ScoreboardGames", GameId=f"{PAGE}_Week 1_1_1")[0]["Gamelength Number"] = length
    assert nothing_changed(ingest.run(imported, Leaguepedia()))


def test_absurd_numbers_and_dates_are_blank(lck, wiki):
    assert base.whole_number("9" * 5000) is None         # Python refuses to read it at all
    assert base.whole_number("9" * 30) is None           # the database cannot hold it
    assert base.moment("9999-12-31 23:00:00") is None and base.moment("0001-01-01T00:00:00+14:00") is None
    assert base.moment("2027-01-14 08:00:00") == "2027-01-14T08:00:00Z"


def test_a_file_that_stops_in_the_middle_of_a_line_makes_up_no_label(lec, tmp_path):
    path = tmp_path / "cut.csv"
    write_csv(path, game_rows("A1", 1, "2027-01-16 17:00:00", "G2", "Fnatic"))
    text = path.read_text(encoding="utf-8").rstrip()
    path.write_text(text[:text.rindex("\n") + 1] + "A1,complete,LE", encoding="utf-8")
    ingest.upload(OracleCsv(str(path)))
    assert [row["source_key"] for row in pro.labels()] == ["LEC|2027|Winter"]


# ── One source in charge ─────────────────────────────────────────────────────

def test_a_second_source_does_not_move_a_player_to_another_role(lck, wiki, tmp_path):
    """The file has him in the wrong role. Every import would otherwise turn him round again."""
    for table in ("MatchSchedule", "ScoreboardGames"):   # only the first match, so that it is everybody's latest
        wiki.tables[table] = [row for row in wiki.tables[table] if row["MatchId"].endswith("_1")]
    name_everything(lck)
    ingest.run(lck, Leaguepedia())
    path = wiki_week_as_file(wiki, tmp_path)
    competitions.map_label("oracle", "LCK|2026|Rounds 1-2", lck)
    ingest.upload(OracleCsv(path))
    competitions.match_same_spelling()
    text = open(path, encoding="utf-8").read()
    with open(path, "w", encoding="utf-8") as f:
        f.write(text.replace(",top,", ",x,").replace(",mid,", ",top,").replace(",x,", ",mid,"))
    before = everything()["competition_players"]
    [report] = ingest.upload(OracleCsv(path))
    assert report["pool_changes"] == 0 and everything()["competition_players"] == before


def test_taking_one_label_away_leaves_its_source_in_charge(lck):
    competitions.map_label("leaguepedia", "LCK/2026 Season/Road to MSI", lck)
    competitions.map_label("oracle", "LCK|2026|Rounds 1-2", lck)
    competitions.unmap_label("leaguepedia", PAGE)
    assert pro.main_source(lck) == "leaguepedia"

    other = competitions.add("LCK", 2026, "Rounds 3-5", "LCK 2026 Rounds 3-5", "Korea", "Asia/Seoul")
    competitions.map_label("leaguepedia", PAGE, lck)
    competitions.map_label("leaguepedia", "LCK/2026 Season/Road to MSI", other)
    assert (pro.main_source(lck), pro.main_source(other)) == ("leaguepedia", "leaguepedia")


def test_labels_changed_during_the_download_stop_the_import(imported, wiki, monkeypatch):
    """The fixture list in hand no longer fits the labels: storing it could cancel matches."""
    source, real_fetch = Leaguepedia(), Leaguepedia.fetch

    def slow_fetch(self, *args, **kwargs):
        batch = real_fetch(self, *args, **kwargs)
        competitions.map_label("leaguepedia", "LCK/2026 Season/Road to MSI", imported)
        return batch

    monkeypatch.setattr(Leaguepedia, "fetch", slow_fetch)
    with pytest.raises(ingest.IngestError, match="again"):
        ingest.run(imported, source)


# ── Names ────────────────────────────────────────────────────────────────────

def test_everyone_new_in_two_sources_at_once_is_not_created_twice(lck, wiki, tmp_path):
    """The site admin fetched the wiki and uploaded a file before accepting any name."""
    ingest.run(lck, Leaguepedia())
    competitions.map_label("oracle", "LCK|2026|Rounds 1-2", lck)
    ingest.upload(OracleCsv(wiki_week_as_file(wiki, tmp_path)))
    competitions.add_the_new_ones()
    assert count("players") == 62 and count("pro_teams") == 10
    assert competitions.match_same_spelling() == 10      # the file's names are now a suggestion
    assert competitions.unmapped() == {"teams": [], "players": []}


def test_pressing_new_player_twice_makes_one_player(empty):
    first = competitions.new_player("leaguepedia", "Zeus", "Zeus")
    with pytest.raises(competitions.CompetitionError):
        competitions.new_player("leaguepedia", "Zeus", "Zeus")
    assert count("players") == 1 and pro.player_id("leaguepedia", "Zeus") == first


# ── Days, and leagues outside Korea ──────────────────────────────────────────

def test_the_last_evening_of_an_american_season_is_not_cut_off(empty, riot):
    """17:00 in Los Angeles on the last day is already the next day in UTC."""
    number = competitions.add("LCS", 2027, "Lock-In", "LCS 2027 Lock-In", "Americas", "America/Los_Angeles",
                              starts_on="2027-01-23", ends_on="2027-03-14", lolesports_league_id="1")
    riot.clear()
    riot[None] = {"pages": {}, "events": [event("1", "2027-03-15T00:00:00Z", "unstarted", "Team Liquid", "FlyQuest", 0, 0),
                                          event("2", "2027-01-23T02:00:00Z", "completed", "Old", "Season", 2, 0)]}
    for name in ("Team Liquid", "FlyQuest", "Old", "Season"):
        competitions.new_team("lolesports", name)
    ingest.schedule(number, Lolesports())
    assert [row["match_date"] for row in db.query("SELECT match_date FROM pro_series")] == ["2027-03-14"]


@pytest.mark.parametrize("wrong", ["1 April 2027", "2027-4-1", "", 5])
def test_days_that_are_not_days_are_refused(imported, wrong):
    with pytest.raises(competitions.CompetitionError, match="day"):
        competitions.knock_out(imported, helpers.tid("T1"), wrong)
    with pytest.raises(competitions.CompetitionError, match="day"):
        competitions.set_dates(imported, wrong, "2027-06-01", True)


# ── Politeness ───────────────────────────────────────────────────────────────

def test_told_to_stay_away_for_long_it_stays_away(lck, wiki):
    wiki.queue = [Answer("busy", status=503, headers={"Retry-After": "7200"})]
    with pytest.raises(base.SourceError, match="slow down"):
        ingest.run(lck, Leaguepedia())
    assert len(wiki.asked) == 1                          # not asked again before the two hours are over


def test_a_result_that_never_comes_is_not_asked_for_all_season(imported, wiki, set_clock):
    """A forfeited match has a result and no statistics, ever. After a few days the daily fetch is enough."""
    wiki.match(10).update(Team2Score="1", Winner="1")
    ingest.run(imported, Leaguepedia())
    assert competitions.waiting_for_results(imported)
    set_clock(2026, 4, 12, 12, 0)
    assert not competitions.waiting_for_results(imported)


# ── A match that is struck off after it was played ───────────────────────────

def test_a_struck_off_match_with_statistics_is_pointed_out(imported, wiki):
    wiki.match(1)["IsNullified"] = "1"
    report = ingest.run(imported, Leaguepedia())
    assert report["days"] == ["2026-04-01"]
    assert any("cancelled" in text and "2026-04-01" in text and "do not count" in text for text in report["problems"])


# ── Half-finished writes ─────────────────────────────────────────────────────

@pytest.mark.parametrize("name", ["save_player_line", "save_team_line", "take_over_game", "delete_player_line"])
def test_a_game_that_breaks_half_way_stays_as_it_was(imported, wiki, monkeypatch, name):
    """Two corrections in one game and a break after the first write: that game keeps all its old numbers."""
    wiki.line("Week 1_1_1", "Zeus")["Kills"] = "6"
    wiki.line("Week 1_1_1", "Kanavi")["Link"] = "Bluffing"
    wiki.line("Week 1_2_1", "Bdd")["Kills"] = "11"
    wiki.rows("ScoreboardGames", GameId=f"{PAGE}_Week 1_1_1")[0]["Team2Dragons"] = "4"
    before = json.dumps([dict(line("Zeus")), dict(team_line("Hanwha Life Esports"))])
    real, seen = getattr(pro, name), []
    game_id = line("Zeus")["game_id"]

    def breaks(number, *args):
        real(number, *args)
        if number == game_id:
            seen.append(number)
            raise RuntimeError("power cut")

    monkeypatch.setattr(pro, name, breaks)
    report = ingest.run(imported, Leaguepedia())
    if name == "take_over_game":                         # nothing was renamed here
        assert not seen and line("Zeus")["kills"] == 6
        return
    assert seen and any("could not be stored" in text for text in report["problems"])
    assert json.dumps([dict(line("Zeus")), dict(team_line("Hanwha Life Esports"))]) == before
    assert line("Bdd")["kills"] == 11                    # the other game came in


def test_four_imports_at_the_same_moment_store_it_once(lck, wiki):
    """The job and an impatient site admin."""
    name_everything(lck)
    reports = []
    threads = [threading.Thread(target=lambda: reports.append(ingest.run(lck, Leaguepedia()))) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(report["new_games"] for report in reports) == [0, 0, 0, 21]
    assert (count("pro_series"), count("pro_games"), count("player_games")) == (10, 21, 210)


def test_a_correction_is_scored_the_same_in_both_leagues_and_only_once(imported, wiki):
    two_leagues(imported)
    wiki.line("Week 1_1_1", "Zeus")["Kills"] = "6"
    ingest.run(imported, Leaguepedia())
    scoring.score_waiting_days()
    first = [points(league, "Top") for league in (2, 3)]
    ingest.run(imported, Leaguepedia())
    scoring.score_waiting_days()
    assert [points(league, "Top") for league in (2, 3)] == first and first[0] == first[1]


def test_only_leagues_of_this_competition_have_work_to_do(imported, wiki):
    """League 3 plays another competition in the same days."""
    two_leagues(imported)
    other = competitions.add("LEC", 2026, "Spring", "LEC 2026 Spring", "Europe", "Europe/Berlin")
    db.query("UPDATE league_competitions SET competition_id = ? WHERE league_id = 3", (other,))
    wiki.line("Week 1_1_1", "Zeus")["Kills"] = "6"
    ingest.run(imported, Leaguepedia())
    assert [tuple(row) for row in db.query("SELECT league_id, match_date FROM scores_due")] == [(2, "2026-04-01")]


def test_a_new_team_gets_the_short_name_that_we_know(empty):  # noqa: F811
    short = lambda number: pro.team(number)["short_name"]
    assert short(competitions.new_team("leaguepedia", "Hanwha Life Esports")) == "HLE"
    assert short(competitions.new_team("leaguepedia", "gen.g")) == "GEN"
    assert short(competitions.new_team("leaguepedia", "Someone New")) == "Someone New"          # never a guess
    assert short(competitions.new_team("leaguepedia", "Gen.G Esports")) == "Gen.G Esports"      # GEN is taken
    for name in pro_team_colours():
        assert name in competitions.SHORT_NAMES.values(), f"{name} has colours, but no team gets this short name"


def pro_team_colours():
    return json.loads((Path(__file__).parents[1] / "data" / "pro_team_colours.json").read_text(encoding="utf-8"))
