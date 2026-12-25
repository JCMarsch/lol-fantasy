"""Pro data: the sources, name matching, the import and what the site admin can do.

Leaguepedia is played by tests/data/leaguepedia/: one recorded week of the LCK. Nothing here
goes to the network.
"""

import copy
import csv
import json
import os

import pytest
import requests

import clock
from database import connection as db
from database import pro
from integrations import base, leaguepedia, lolesports
from integrations.leaguepedia import Leaguepedia
from integrations.lolesports import Lolesports
from integrations.oracle_csv import OracleCsv
from services import competitions, ingest, rosters, rules, scoring
from tests import helpers

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECORDED = os.path.join(PROJECT, "tests", "data", "leaguepedia")
PAGE = "LCK/2026 Season/Rounds 1-2"
CUP = "LCK/2026 Season/Cup"
FILES = {"MatchSchedule": "matches", "ScoreboardGames": "games", "ScoreboardPlayers": "players",
         "TournamentPlayers": "roster", "TournamentGroups": "groups", "Tournaments": "tournaments"}


# ── A pretend Leaguepedia ────────────────────────────────────────────────────

class Answer:
    def __init__(self, body, status=200, headers=None):
        self.body, self.status_code, self.headers = body, status, headers or {}

    def json(self):
        if isinstance(self.body, str):
            raise ValueError("not JSON")
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


class Wiki:
    """The recorded rows, which a test may change. `queue` = answers to give before the real ones."""

    def __init__(self):
        self.tables = {}
        for table, name in FILES.items():
            with open(os.path.join(RECORDED, f"{name}.json"), encoding="utf-8") as f:
                self.tables[table] = [row["title"] for row in json.load(f)["cargoquery"]]
        self.queue, self.asked, self.waits = [], [], []

    def get(self, url, params=None, headers=None, timeout=None):
        self.asked.append((params, headers))
        if self.queue:
            return self.queue.pop(0)
        rows = self.tables[params["tables"]]
        if params["tables"] != "Tournaments":            # only the pages that were asked for
            rows = [row for row in rows if "OverviewPage" not in row or f"'{row['OverviewPage']}'" in params["where"]]
        page = rows[params["offset"]:params["offset"] + params["limit"]]
        return Answer({"cargoquery": [{"title": copy.deepcopy(row)} for row in page]})

    def rows(self, table, **where):
        return [row for row in self.tables[table] if all(row[k] == v for k, v in where.items())]

    def line(self, game, link):
        """One player's row in one game, such as line('Week 1_1_1', 'Zeus')."""
        [row] = self.rows("ScoreboardPlayers", GameId=f"{PAGE}_{game}", Link=link)
        return row

    def match(self, number):
        [row] = self.rows("MatchSchedule", MatchId=f"{PAGE}_Week 1_{number}")
        return row


@pytest.fixture
def wiki(monkeypatch):
    fake = Wiki()
    monkeypatch.setattr(leaguepedia.requests, "get", fake.get)
    monkeypatch.setattr(leaguepedia.time, "sleep", fake.waits.append)
    return fake


@pytest.fixture
def empty(tmp_path, monkeypatch, set_clock):
    set_clock(2026, 4, 6, 12, 0)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "pro.db"))
    db.create(str(tmp_path / "pro.db"))


@pytest.fixture
def lck(empty, wiki):
    """The competition, with its Leaguepedia page mapped. No names are known yet."""
    number = competitions.add("LCK", 2026, "Rounds 1-2", "LCK 2026 Rounds 1-2", "Korea", "Asia/Seoul",
                              starts_on="2026-04-01", ends_on="2026-05-31", lolesports_league_id="9876")
    competitions.map_label("leaguepedia", PAGE, number)
    return number


def name_everything(competition_id):
    """What the site admin does on a new competition: import, accept the new names."""
    ingest.run(competition_id, Leaguepedia())
    competitions.add_the_new_ones()


@pytest.fixture
def imported(lck):
    name_everything(lck)
    ingest.run(lck, Leaguepedia())
    return lck


def count(table):
    return db.one(f"SELECT COUNT(*) AS n FROM {table}")["n"]


TABLES = ("competitions", "competition_sources", "pro_teams", "pro_team_names", "players", "player_names",
          "competition_teams", "competition_players", "pro_series", "pro_games", "player_games", "team_games",
          "scores_due", "site_settings")


def everything():
    return {table: sorted((tuple(row) for row in db.query(f"SELECT * FROM {table}")), key=repr) for table in TABLES}


def line(player_name, game_no=1, day="2026-04-01"):
    return db.one("""SELECT x.* FROM player_games x JOIN players p ON p.id = x.player_id
                     JOIN pro_games g ON g.id = x.game_id JOIN pro_series s ON s.id = g.series_id
                     WHERE p.name = ? AND g.game_no = ? AND s.match_date = ?""", (player_name, game_no, day))


def team_line(team_name, game_no=1, day="2026-04-01"):
    return db.one("""SELECT x.* FROM team_games x JOIN pro_teams t ON t.id = x.pro_team_id
                     JOIN pro_games g ON g.id = x.game_id JOIN pro_series s ON s.id = g.series_id
                     WHERE t.name = ? AND g.game_no = ? AND s.match_date = ?""", (team_name, game_no, day))


def two_leagues(competition_id):
    """Two running leagues on this competition with the same rosters and the week of the recording."""
    for league_id in (2, 3):
        db.query("""INSERT INTO leagues (id, name, season_label, max_teams, created_at)
                    VALUES (?, ?, '2026', 8, '2026-03-01T00:00:00Z')""", (league_id, f"League{league_id}"))
        db.query("INSERT INTO league_competitions (league_id, competition_id, position) VALUES (?, ?, 1)",
                 (league_id, competition_id))
        helpers.set_rules(league_id, rules.make("Like 2026"))
        db.query("INSERT INTO fantasy_teams (id, league_id, name) VALUES (?, ?, 'Testers')",
                 (league_id * 100, league_id))
        db.query("""INSERT INTO fantasy_weeks (league_id, week_no, label, starts_on, ends_on)
                    VALUES (?, 1, 'Week 1', '2026-03-30', '2026-04-05')""", (league_id,))
        db.query("UPDATE leagues SET status = 'active' WHERE id = ?", (league_id,))
        rosters.change(league_id, helpers.SLOTS,
                       {league_id * 100: ([], [helpers.player("Zeus"), helpers.pro_team("Hanwha Life Esports")])},
                       "2026-04-01", "draft")


def points(league_id, slot, day="2026-04-01"):
    row = db.one("SELECT * FROM scores WHERE league_id = ? AND match_date = ? AND slot = ?", (league_id, day, slot))
    return (row["points"], row["is_partial"]) if row else None


# ── Unknown names and labels are listed, never guessed ───────────────────────

def test_the_first_import_lists_every_name_and_stores_nothing_that_needs_one(lck, wiki):
    report = ingest.run(lck, Leaguepedia())

    assert len(report["unknown_teams"]) == 10 and "HANJIN BRION" in report["unknown_teams"]
    assert len(report["unknown_players"]) == 62          # 64 places on team lists, two men on two; no coaches
    loki = [p for p in report["unknown_players"] if p["key"] == "Loki (Lee Sang-min)"]
    assert loki == [{"key": "Loki (Lee Sang-min)", "name": "Loki", "team": "HANJIN BRION", "role": "Mid"}]
    for table in ("pro_teams", "players", "pro_series", "pro_games", "competition_players"):
        assert count(table) == 0, table

    waiting = competitions.unmapped()
    assert len(waiting["teams"]) == 10 and len(waiting["players"]) == 62
    assert all(entry["candidates"] == [] for entry in waiting["teams"] + waiting["players"])


def test_other_pages_of_the_season_are_listed_and_not_read(lck, wiki):
    report = ingest.run(lck, Leaguepedia())
    assert CUP in report["unknown_labels"] and PAGE not in report["unknown_labels"]
    assert pro.label("leaguepedia", CUP)["competition_id"] is None
    assert all(f"'{CUP}'" not in params["where"] for params, _ in wiki.asked if params["tables"] != "Tournaments")


def test_the_week_comes_in_once_the_names_are_known(lck, wiki):
    name_everything(lck)
    report = ingest.run(lck, Leaguepedia())

    assert report["problems"] == [] and report["unknown_teams"] == [] and report["unknown_players"] == []
    assert (report["new_series"], report["new_games"]) == (10, 21)
    assert [count(t) for t in ("pro_series", "pro_games", "player_games", "team_games")] == [10, 21, 210, 42]
    assert count("competition_players") == 62
    assert report["days"] == ["2026-04-01", "2026-04-02", "2026-04-03", "2026-04-04", "2026-04-05"]

    first = pro.series(db.one("SELECT MIN(id) AS id FROM pro_series")["id"])
    assert (first["name_a"], first["name_b"]) == ("Hanwha Life Esports", "HANJIN BRION")
    assert (first["wins_a"], first["wins_b"], first["best_of"], first["state"]) == (2, 0, 3, "finished")
    assert (first["starts_at"], first["match_date"], first["games"]) == ("2026-04-01T08:00:00Z", "2026-04-01", 2)

    zeus = line("Zeus")
    assert (zeus["champion"], zeus["kills"], zeus["deaths"], zeus["assists"], zeus["cs"], zeus["win"]) == \
        ("Jayce", 4, 1, 4, 316, 1)
    brion = team_line("HANJIN BRION")
    assert (brion["win"], brion["barons"], brion["dragons"], brion["deaths"]) == (0, 0, 1, 16)

    # A wiki page name keeps its bracket as the key, and people see the name without it.
    assert pro.player_id("leaguepedia", "Loki (Lee Sang-min)") == helpers.pid("Loki")
    in_pool = db.one("SELECT * FROM competition_players WHERE player_id = ?", (helpers.pid("Teddy"),))
    assert (in_pool["role"], in_pool["active"], in_pool["set_by_admin"]) == ("ADC", 1, 0)


def test_a_new_spelling_waits_and_is_not_matched_by_itself(lck, wiki):
    name_everything(lck)
    wiki.line("Week 1_1_1", "Zeus")["Link"] = "Zeus (Choi Woo-je)"      # the wiki renamed one page

    report = ingest.run(lck, Leaguepedia())
    assert [p["key"] for p in report["unknown_players"]] == ["Zeus (Choi Woo-je)"]
    assert report["new_games"] == 20                     # the game with the unknown name waits as a whole
    assert line("Peanut") is None and line("Kanavi") is None and line("Kanavi", game_no=2)

    [entry] = competitions.unmapped()["players"]
    assert entry["candidates"] == [helpers.pid("Zeus")]  # a suggestion
    assert competitions.match_same_spelling() == 0       # but he has a Leaguepedia name already: could be another Zeus
    assert competitions.add_the_new_ones() == 0
    assert count("players") == 62

    competitions.map_player("leaguepedia", "Zeus (Choi Woo-je)", helpers.pid("Zeus"))     # a person decides
    assert competitions.unmapped()["players"] == []
    assert ingest.run(lck, Leaguepedia())["new_games"] == 1
    assert line("Zeus")["kills"] == 4


def test_names_known_from_another_source_are_suggested_and_accepted_by_a_person(lck, wiki):
    """2026 was imported under 'legacy'. The same spelling is a suggestion, not a match."""
    for name in ("T1", "Gen.G"):
        competitions.new_team("legacy", name)
    faker = competitions.new_player("legacy", "Faker", "Faker")

    ingest.run(lck, Leaguepedia())
    assert pro.team_id("leaguepedia", "T1") is None and pro.player_id("leaguepedia", "Faker") is None

    assert competitions.match_same_spelling() == 3
    assert pro.player_id("leaguepedia", "Faker") == faker
    competitions.add_the_new_ones()
    assert (count("pro_teams"), count("players")) == (10, 62)         # nobody twice


def test_two_new_people_with_one_name_stay_two(empty):
    first = competitions.new_player("legacy", "Smash", "Smash")
    second = competitions.new_player("csv", "Smash", "Smash")
    assert first != second and pro.players_spelled("smash", "smash") == [first, second]
    with pytest.raises(competitions.CompetitionError, match="already a team"):
        competitions.new_team("legacy", "T1") and competitions.new_team("oracle", "t1")


# ── Running it again ─────────────────────────────────────────────────────────

def test_running_it_twice_changes_nothing(imported, set_clock):
    before = everything()
    db.query("DELETE FROM scores_due")
    set_clock(2026, 4, 7, 9, 0)                          # a day later: no timestamp may move either
    report = ingest.run(imported, Leaguepedia())

    assert [report[k] for k in ("new_series", "changed_series", "new_games", "changed_games", "pool_changes")] == [0] * 5
    assert report["days"] == [] and count("scores_due") == 0
    assert everything() == {**before, "scores_due": []}


def test_fixtures_alone_change_nothing_either(imported):
    before = everything()
    report = ingest.schedule(imported, Leaguepedia())
    assert report["changed_series"] == 0
    after = everything()
    assert {t: after[t] for t in TABLES if t != "site_settings"} == {t: before[t] for t in TABLES if t != "site_settings"}


# ── Late corrections ─────────────────────────────────────────────────────────

def test_a_late_correction_rescores_the_day_in_every_league(imported, wiki):
    two_leagues(imported)
    scoring.queue_day(imported, "2026-04-01", "2026-04-02T00:00:00Z")
    scoring.score_waiting_days()
    before = {league: points(league, "Top") for league in (2, 3)}
    team_before = points(2, "Team")

    wiki.line("Week 1_1_1", "Zeus")["Kills"] = "6"                      # was 4
    wiki.rows("ScoreboardGames", GameId=f"{PAGE}_Week 1_1_1")[0]["Team2Dragons"] = "4"      # was 3
    report = ingest.run(imported, Leaguepedia())
    assert report["changed_games"] == 1 and report["days"] == ["2026-04-01"]
    assert count("scores_due") == 2
    scoring.score_waiting_days()

    share = 1                                            # a 2-0: every game counts in full
    for league in (2, 3):
        assert points(league, "Top") == (before[league][0] + 2 * 3 * share, 0)
    assert points(2, "Team")[0] == team_before[0] + 1
    assert count("scores_due") == 0


def test_a_corrected_result_counts_too(imported, wiki):
    two_leagues(imported)
    wiki.match(1)["Team2Score"] = "1"                    # it was 2-1 after all, and the third game is missing
    wiki.match(1)["Winner"] = "1"
    report = ingest.run(imported, Leaguepedia())
    assert report["days"] == ["2026-04-01"]
    scoring.score_waiting_days()
    assert points(2, "Top")[1] == 1                      # marked partial until the third game arrives


def test_a_line_given_to_somebody_else_is_taken_from_the_first(imported, wiki):
    wiki.line("Week 1_1_1", "Kanavi")["Link"] = "Bluffing"      # the source now says a substitute played
    report = ingest.run(imported, Leaguepedia())
    assert report["changed_games"] == 1
    assert line("Kanavi") is None and line("Kanavi", game_no=2) is not None and line("Bluffing")["kills"] == 4
    assert db.one("""SELECT COUNT(*) AS n FROM player_games x JOIN pro_games g ON g.id = x.game_id
                     WHERE g.source_game_id = ?""", (f"{PAGE}_Week 1_1_1",))["n"] == 10


def test_what_a_person_typed_stays(imported, wiki):
    two_leagues(imported)
    zeus = line("Zeus")
    competitions.correct_player_game(zeus["game_id"], zeus["player_id"], kills=9, deaths=0)
    assert count("scores_due") == 2
    brion = db.one("SELECT pro_team_id FROM team_games WHERE game_id = ? AND win = 0", (zeus["game_id"],))
    competitions.correct_team_game(zeus["game_id"], brion["pro_team_id"], dragons=0)
    competitions.set_player(imported, zeus["player_id"], helpers.tid("T1"), "Mid")

    wiki.line("Week 1_1_1", "Zeus")["Kills"] = "1"
    ingest.run(imported, Leaguepedia())
    assert (line("Zeus")["kills"], line("Zeus")["deaths"]) == (9, 0)
    assert team_line("HANJIN BRION")["dragons"] == 0
    in_pool = pro.pool_row(imported, zeus["player_id"])
    assert (in_pool["role"], in_pool["pro_team_id"], in_pool["set_by_admin"]) == ("Mid", helpers.tid("T1"), 1)

    competitions.remove_corrections(zeus["game_id"])
    competitions.let_the_source_decide(imported, zeus["player_id"])
    ingest.run(imported, Leaguepedia())
    assert line("Zeus")["kills"] == 1 and team_line("HANJIN BRION")["dragons"] == 1
    assert pro.pool_row(imported, zeus["player_id"])["role"] == "Top"


def test_a_corrected_death_changes_the_team_total(imported):
    zeus = line("Zeus")
    before = team_line("Hanwha Life Esports")["deaths"]
    competitions.correct_player_game(zeus["game_id"], zeus["player_id"], deaths=zeus["deaths"] + 2)
    assert team_line("Hanwha Life Esports")["deaths"] == before + 2
    competitions.correct_player_game(zeus["game_id"], zeus["player_id"], deaths=None)
    assert team_line("Hanwha Life Esports")["deaths"] is None
    for wrong in ({"kills": -1}, {"kills": "4"}, {"win": None}, {"champion": None}, {"gold": 3}):
        with pytest.raises(competitions.CompetitionError):
            competitions.correct_player_game(zeus["game_id"], zeus["player_id"], **wrong)


# ── Blank statistics ─────────────────────────────────────────────────────────

def test_a_blank_stays_blank_and_a_known_number_is_never_blanked(lck, wiki):
    name_everything(lck)
    wiki.line("Week 1_1_1", "Zeus")["CS"] = ""
    wiki.line("Week 1_1_1", "Zeus")["Deaths"] = None
    wiki.rows("ScoreboardGames", GameId=f"{PAGE}_Week 1_1_1")[0]["Team2Barons"] = ""
    ingest.run(lck, Leaguepedia())

    assert (line("Zeus")["cs"], line("Zeus")["deaths"]) == (None, None)
    hanwha = team_line("Hanwha Life Esports")
    assert hanwha["barons"] is None and hanwha["deaths"] is None        # one blank, and the total is unknown
    two_leagues(lck)
    scoring.queue_day(lck, "2026-04-01", "2026-04-02T00:00:00Z")
    scoring.score_waiting_days()
    assert points(2, "Top")[1] == 1 and points(2, "Team")[1] == 1

    wiki.line("Week 1_1_1", "Zeus")["CS"] = "316"        # filled in later: taken
    ingest.run(lck, Leaguepedia())
    assert line("Zeus")["cs"] == 316
    wiki.line("Week 1_1_1", "Zeus")["CS"] = ""           # lost again at the source: kept
    assert ingest.run(lck, Leaguepedia())["changed_games"] == 0
    assert line("Zeus")["cs"] == 316


@pytest.mark.parametrize("text", ["", None, "  ", "-1", "2.5", "n/a", "nan", "inf"])
def test_unreadable_numbers_are_blank_not_zero(text):
    assert base.whole_number(text) is None
    assert base.whole_number("0") == 0 and base.whole_number(" 7.0 ") == 7


# ── The fixture list ─────────────────────────────────────────────────────────

def test_a_postponed_match_moves_and_a_dropped_one_is_cancelled(lck, wiki):
    """Matches still to play: change the recording so that two of them have not happened."""
    name_everything(lck)
    for number in (9, 10):
        wiki.match(number).update(Winner="", Team1Score="", Team2Score="")
    wiki.tables["ScoreboardGames"] = [r for r in wiki.tables["ScoreboardGames"]
                                      if not r["MatchId"].endswith(("_9", "_10"))]
    ingest.run(lck, Leaguepedia())
    ids = [row["id"] for row in db.query("SELECT id FROM pro_series ORDER BY id")]
    assert len(ids) == 10

    wiki.match(9)["DateTime UTC"] = "2026-04-08 08:00:00"               # postponed
    removed = wiki.match(10)
    wiki.tables["MatchSchedule"].remove(removed)
    report = ingest.schedule(lck, Leaguepedia())
    assert report["new_series"] == 0 and count("pro_series") == 10
    assert pro.series(ids[8])["match_date"] == "2026-04-08"
    assert pro.series(ids[9])["state"] == "cancelled"
    assert any("cancelled" in text for text in report["problems"])

    wiki.tables["MatchSchedule"].append(removed)         # listed again
    ingest.schedule(lck, Leaguepedia())
    assert pro.series(ids[9])["state"] == "scheduled" and count("pro_series") == 10


def test_nothing_is_cancelled_while_a_team_name_is_unknown(lck, wiki):
    name_everything(lck)
    wiki.match(1).update(Winner="", Team1Score="", Team2Score="")        # still to be played
    wiki.tables["ScoreboardGames"] = [r for r in wiki.tables["ScoreboardGames"] if not r["MatchId"].endswith("_1")]
    ingest.run(lck, Leaguepedia())
    wiki.match(1)["Team2"] = "BRION"                     # an old spelling slipped in
    report = ingest.schedule(lck, Leaguepedia())
    assert report["unknown_teams"] == ["BRION"]
    assert count("pro_series") == 10
    assert db.one("SELECT COUNT(*) AS n FROM pro_series WHERE state = 'cancelled'")["n"] == 0


def test_a_match_to_be_decided_gets_its_teams_without_a_second_row(imported, wiki):
    later = {**wiki.match(10), "MatchId": f"{PAGE}_Week 2_1", "Team1": "TBD", "Team2": "TBD",
             "DateTime UTC": "2026-04-11 08:00:00", "BestOf": "5", "Winner": "", "Team1Score": "", "Team2Score": ""}
    wiki.tables["MatchSchedule"].append(later)
    ingest.schedule(imported, Leaguepedia())
    row = db.one("SELECT * FROM pro_series WHERE match_date = '2026-04-11'")
    assert (row["team_a_id"], row["team_b_id"], row["best_of"], row["state"]) == (None, None, 5, "scheduled")

    later.update(Team1="T1", Team2="Gen.G")
    assert ingest.schedule(imported, Leaguepedia())["new_series"] == 0
    after = db.one("SELECT * FROM pro_series WHERE id = ?", (row["id"],))
    assert (after["team_a_id"], after["team_b_id"]) == (helpers.tid("T1"), helpers.tid("Gen.G"))


def test_the_day_is_the_local_day(lck, wiki):
    name_everything(lck)
    wiki.match(1)["DateTime UTC"] = "2026-03-31 16:00:00"               # 1 April in Seoul
    ingest.run(lck, Leaguepedia())
    assert db.one("SELECT match_date FROM pro_series ORDER BY id LIMIT 1")["match_date"] == "2026-04-01"


# ── All or nothing, and one bad item ─────────────────────────────────────────

def test_an_import_cut_off_half_way_leaves_nothing(lck, wiki, monkeypatch):
    name_everything(lck)
    before = everything()

    def broken(*args, **kwargs):
        raise RuntimeError("power cut")

    monkeypatch.setattr(pro, "set_pool_row", broken)     # after all series and games are written
    with pytest.raises(RuntimeError):
        ingest.run(lck, Leaguepedia())
    assert everything() == before


def test_one_bad_game_does_not_stop_the_others(lck, wiki):
    name_everything(lck)
    wiki.rows("ScoreboardGames", GameId=f"{PAGE}_Week 1_1_2")[0]["N GameInMatch"] = "1"     # two games number 1
    wiki.rows("ScoreboardGames", GameId=f"{PAGE}_Week 1_2_1")[0]["WinTeam"] = ""
    wiki.match(3)["BestOf"] = "9"                        # the database refuses a best of 9
    report = ingest.run(lck, Leaguepedia())

    assert count("pro_series") == 9
    assert report["new_games"] == 21 - 1 - 1 - 2
    assert any("same number" in text for text in report["problems"])
    assert any("no winner" in text for text in report["problems"])
    assert any("could not be stored" in text for text in report["problems"])
    assert line("Zeus")["champion"] == "Jayce"           # the first of the two was kept


# ── Politeness towards Leaguepedia ───────────────────────────────────────────

def test_it_says_what_it_is_and_waits_between_questions(lck, wiki):
    ingest.run(lck, Leaguepedia())
    assert {headers["User-Agent"] for _, headers in wiki.asked} == {leaguepedia.USER_AGENT}
    assert all(params["maxlag"] == 5 for params, _ in wiki.asked)
    assert wiki.waits == [leaguepedia.PAUSE_SECONDS] * len(wiki.asked)


def test_it_backs_off_when_told_to(lck, wiki):
    wiki.queue = [Answer({"error": {"code": "ratelimited", "info": "slow down"}}),
                  Answer("busy", status=429, headers={"Retry-After": "90"})]
    assert ingest.schedule(lck, Leaguepedia())["unknown_teams"]
    assert wiki.waits[:5] == [3, 15, 3, 90, 3]


@pytest.mark.parametrize("answer, said", [
    (Answer({"error": {"code": "ratelimited"}}), "slow down"),
    (Answer("<html>Are you human?</html>"), "no data"),
    (Answer("<html>Forbidden</html>", status=403), "status 403"),
    (Answer({"error": {"code": "badfield", "info": "No such field"}}), "No such field"),
])
def test_it_gives_up_plainly_and_stores_nothing(lck, wiki, answer, said):
    before = everything()
    wiki.queue = [answer] * 4
    with pytest.raises(base.SourceError, match=said):
        ingest.run(lck, Leaguepedia())
    assert everything() == before


def test_it_reads_every_page_of_a_long_answer(lck, wiki, monkeypatch):
    monkeypatch.setattr(leaguepedia, "PAGE_SIZE", 50)
    name_everything(lck)
    assert ingest.run(lck, Leaguepedia())["new_games"] == 21
    assert count("player_games") == 210
    assert max(params["offset"] for params, _ in wiki.asked if params["tables"] == "ScoreboardPlayers") == 200


def test_a_competition_without_a_page_says_so(empty, wiki):
    number = competitions.add("LEC", 2027, "Winter", "LEC 2027 Winter", "Europe", "Europe/Berlin")
    report = ingest.run(number, Leaguepedia())
    assert "No Leaguepedia page" in report["problems"][0] and wiki.asked == []
    with pytest.raises(ingest.IngestError):
        ingest.run(99, Leaguepedia())


# ── The pool, knocked-out teams, standings ───────────────────────────────────

def test_a_knocked_out_team_leaves_the_pool(imported, wiki):
    two_leagues(imported)
    pool_size = db.one("SELECT COUNT(*) AS n FROM league_players WHERE league_id = 2")["n"]
    t1 = helpers.tid("T1")
    competitions.knock_out(imported, t1, "2026-04-05")
    assert db.one("SELECT COUNT(*) AS n FROM league_players WHERE league_id = 2")["n"] == pool_size - 5
    ingest.run(imported, Leaguepedia())                  # an import does not bring them back
    assert db.one("SELECT COUNT(*) AS n FROM league_players WHERE league_id = 3 AND pro_team_id = ?", (t1,))["n"] == 0
    competitions.bring_back(imported, t1)
    assert db.one("SELECT COUNT(*) AS n FROM league_players WHERE league_id = 2")["n"] == pool_size
    with pytest.raises(competitions.CompetitionError):
        competitions.knock_out(imported, 999, "2026-04-05")


def test_knocked_out_is_only_suggested(imported, wiki):
    assert competitions.possibly_out(imported) == []     # nothing left to play: no telling
    later = {**wiki.match(10), "MatchId": f"{PAGE}_Week 2_1", "Team1": "T1", "Team2": "Gen.G",
             "DateTime UTC": "2026-04-11 08:00:00", "Winner": "", "Team1Score": "", "Team2Score": ""}
    wiki.tables["MatchSchedule"].append(later)
    ingest.schedule(imported, Leaguepedia())
    assert len(competitions.possibly_out(imported)) == 8
    assert all(row["out_since"] is None for row in pro.competition_teams(imported))

    competitions.knock_out(imported, helpers.tid("T1"), "2026-04-06")
    report = ingest.schedule(imported, Leaguepedia())
    assert report["problems"] == ["T1 is marked as knocked out but still has a match to play."]


def test_standings_are_added_up_from_the_series_group_by_group(imported, wiki):
    for row in wiki.tables["TournamentGroups"]:          # the recorded groups are the Cup's: use them here
        row["OverviewPage"] = PAGE
        row["Team"] = {"BRION": "HANJIN BRION", "DRX": "Kiwoom DRX"}.get(row["Team"], row["Team"])
    ingest.schedule(imported, Leaguepedia())
    table = competitions.standings(imported)
    assert [row["group"] for row in table] == ["Group Baron"] * 5 + ["Group Elder"] * 5
    by_name = {row["short_name"]: row for row in table}
    hanwha = by_name["Hanwha Life Esports"]
    assert (hanwha["series_won"], hanwha["series_lost"], hanwha["games_won"], hanwha["games_lost"]) == (1, 1, 2, 2)
    kt = by_name["KT Rolster"]
    assert (kt["series_won"], kt["series_lost"], kt["games_won"], kt["games_lost"]) == (2, 0, 4, 1)
    assert sum(row["series_won"] for row in table) == sum(row["series_lost"] for row in table) == 10
    assert competitions.standings(imported, stage="Road to MSI")[0]["series_won"] == 0


def test_the_matches_page_has_what_it_needs(imported):
    week = competitions.matches(imported, "2026-04-01", "2026-04-02")
    assert len(week) == 4 and week[0]["short_a"] == "Hanwha Life Esports"
    detail = competitions.match_detail(week[0]["id"])
    assert [g["game"]["game_no"] for g in detail["games"]] == [1, 2]
    assert len(detail["games"][0]["players"]) == 10 and len(detail["games"][0]["teams"]) == 2
    assert competitions.match_detail(999) is None


def test_the_results_job_knows_when_to_ask_again(imported, wiki, set_clock):
    set_clock(2026, 4, 6, 12, 0)
    assert not competitions.waiting_for_results(imported)
    wiki.match(10).update(Team2Score="1", Winner="1")    # 2-1, and the third game is not there yet
    ingest.run(imported, Leaguepedia())
    assert competitions.waiting_for_results(imported)


# ── The lolesports fixture list ──────────────────────────────────────────────

def event(number, start, state, team_a, team_b, wins_a, wins_b):
    return {"type": "match", "startTime": start, "state": state, "blockName": "Week 1",
            "match": {"id": number, "strategy": {"type": "bestOf", "count": 3},
                      "teams": [{"name": team_a, "result": {"gameWins": wins_a}},
                                {"name": team_b, "result": {"gameWins": wins_b}}]}}


@pytest.fixture
def riot(monkeypatch):
    """Two pages: the week, listed the other way round than on the wiki, and one later match."""
    pages = {
        None: {"pages": {"newer": "next"}, "events": [
            event("111", "2026-04-01T08:00:00Z", "completed", "HANJIN BRION", "Hanwha Life Esports", 0, 2),
            {"type": "show", "startTime": "2026-04-01T07:00:00Z"}]},
        "next": {"pages": {}, "events": [
            event("222", "2026-04-11T08:00:00Z", "unstarted", "T1", "Gen.G", 0, 0),
            event("333", "2026-07-30T08:00:00Z", "unstarted", "T1", "Gen.G", 0, 0)]},    # the next split
    }

    wiki_get = requests.get                              # the pretend wiki: both sources use `requests`

    def get(url, params=None, headers=None, timeout=None):
        if url != lolesports.SCHEDULE_URL:
            return wiki_get(url, params=params, headers=headers, timeout=timeout)
        return Answer({"data": {"schedule": pages[params.get("pageToken")]}})

    monkeypatch.setattr(lolesports.requests, "get", get)
    monkeypatch.setattr(lolesports.time, "sleep", lambda seconds: None)
    return pages


def test_lolesports_adds_to_the_fixtures_without_doubling_or_cancelling(imported, riot):
    for name in ("HANJIN BRION", "Hanwha Life Esports", "T1", "Gen.G"):
        competitions.map_team("lolesports", name, helpers.tid(name))
    first_id = db.one("SELECT MIN(id) AS id FROM pro_series")["id"]

    report = ingest.schedule(imported, Lolesports())
    assert (report["new_series"], report["changed_series"], report["problems"]) == (1, 1, [])
    assert count("pro_series") == 11
    first = pro.series(first_id)
    assert first["lolesports_id"] == "111" and (first["wins_a"], first["wins_b"]) == (2, 0)
    assert db.one("SELECT COUNT(*) AS n FROM pro_series WHERE state = 'cancelled'")["n"] == 0

    before = everything()
    assert ingest.schedule(imported, Lolesports())["changed_series"] == 0
    assert everything() == before
    ingest.schedule(imported, Leaguepedia())             # the wiki does not list it, and the wiki is in charge
    assert db.one("SELECT state FROM pro_series WHERE lolesports_id = '222'")["state"] == "cancelled"
    assert ingest.schedule(imported, Lolesports())["changed_series"] == 0         # no going back and forth


def test_lolesports_needs_dates_and_an_id(empty):
    number = competitions.add("LEC", 2027, "Winter", "LEC 2027 Winter", "Europe", "Europe/Berlin")
    with pytest.raises(base.SourceError):
        ingest.schedule(number, Lolesports())


# ── An uploaded CSV ──────────────────────────────────────────────────────────

COLUMNS = ["gameid", "datacompleteness", "league", "year", "split", "playoffs", "date", "game", "position",
           "playername", "playerid", "teamname", "champion", "gamelength", "result", "kills", "deaths",
           "assists", "total cs", "barons", "dragons"]
POSITIONS = ["top", "jng", "mid", "bot", "sup"]


def game_rows(game_id, number, when, winner, loser, league="LEC", split="Winter", **blank):
    """Twelve rows of one game. Players are called like 'G2 mid'."""
    rows = []
    for team, won in ((winner, 1), (loser, 0)):
        shared = {"gameid": game_id, "datacompleteness": "complete", "league": league, "year": "2027",
                  "split": split, "playoffs": "0", "date": when, "game": number, "teamname": team,
                  "gamelength": "1800", "result": won}
        for position in POSITIONS:
            rows.append({**shared, "position": position, "playername": f"{team} {position}",
                         "playerid": f"oe:{team}:{position}", "champion": "Ahri", "kills": 2, "deaths": 1,
                         "assists": 3, "total cs": "" if blank.get("cs") else 200})
        rows.append({**shared, "position": "team", "barons": 1, "dragons": "" if blank.get("dragons") else 2,
                     "deaths": 5})
    return rows


def write_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return str(path)


@pytest.fixture
def lec(empty):
    """A competition outside Korea that only ever gets files."""
    return competitions.add("LEC", 2027, "Winter", "LEC 2027 Winter", "Europe", "Europe/Berlin")


def upload(path, **options):
    """Upload, map, accept the new names, upload again. Returns the last reports."""
    ingest.upload(OracleCsv(path, **options))
    competitions.add_the_new_ones()
    return ingest.upload(OracleCsv(path, **options))


def winter_file(tmp_path, third_game=True, extra=()):
    rows = game_rows("A1", 1, "2027-01-16 23:30:00", "G2", "Fnatic")        # already the 17th in Berlin
    rows += game_rows("A2", 2, "2027-01-17 00:20:00", "Fnatic", "G2", cs=True, dragons=True)
    if third_game:
        rows += game_rows("A3", 3, "2027-01-17 01:10:00", "G2", "Fnatic")
    rows += game_rows("Z1", 1, "2027-01-16 17:00:00", "T1", "Gen.G", league="LCK", split="Cup")
    return write_csv(tmp_path / "file.csv", rows + list(extra))


def test_a_file_waits_until_its_label_and_names_are_known(lec, tmp_path):
    path = winter_file(tmp_path)
    assert ingest.upload(OracleCsv(path)) == []          # no label is mapped yet
    assert [(row["source_key"], row["games_seen"], row["competition_id"]) for row in pro.labels()] == \
        [("LCK|2027|Cup", 1, None), ("LEC|2027|Winter", 3, None)]

    competitions.map_label("oracle", "LEC|2027|Winter", lec)
    [report] = ingest.upload(OracleCsv(path))
    assert report["unknown_teams"] == ["Fnatic", "G2"] and len(report["unknown_players"]) == 10
    assert report["unknown_labels"] == ["LCK|2027|Cup"] and count("pro_games") == 0

    competitions.add_the_new_ones()
    [report] = ingest.upload(OracleCsv(path))
    assert (report["new_series"], report["new_games"], report["problems"]) == (1, 3, [])
    assert count("pro_teams") == 2                       # nothing of the unmapped Cup
    series = db.one("SELECT * FROM pro_series")
    assert (series["match_date"], series["best_of"], series["state"]) == ("2027-01-17", 3, "finished")
    assert (series["wins_a"], series["wins_b"]) == (2, 1)
    assert db.one("SELECT COUNT(*) AS n FROM player_games WHERE cs IS NULL")["n"] == 10
    assert db.one("SELECT COUNT(*) AS n FROM team_games WHERE dragons IS NULL")["n"] == 2
    assert db.one("SELECT minutes FROM pro_games LIMIT 1")["minutes"] == 30.0
    assert db.one("SELECT COUNT(*) AS n FROM competition_players")["n"] == 10

    before = everything()
    [report] = ingest.upload(OracleCsv(path))
    assert (report["new_games"], report["changed_games"], report["changed_series"], report["days"]) == (0, 0, 0, [])
    assert everything() == before


def test_a_series_with_a_missing_game_is_not_called_finished(lec, tmp_path):
    rows = game_rows("A1", 1, "2027-01-16 17:00:00", "G2", "Fnatic")
    rows += game_rows("A3", 3, "2027-01-16 19:00:00", "G2", "Fnatic")       # game 2 has not arrived
    competitions.map_label("oracle", "LEC|2027|Winter", lec)
    upload(write_csv(tmp_path / "part.csv", rows))
    series = db.one("SELECT * FROM pro_series")
    assert series["state"] == "live"                     # 2-0 here would be a sweep that never happened

    rows += game_rows("A2", 2, "2027-01-16 18:00:00", "Fnatic", "G2")
    [report] = ingest.upload(OracleCsv(write_csv(tmp_path / "all.csv", rows)))
    assert report["new_games"] == 1 and report["days"] == ["2027-01-16"]
    series = db.one("SELECT * FROM pro_series")
    assert (series["state"], series["wins_a"], series["wins_b"], count("pro_series")) == ("finished", 2, 1, 1)


@pytest.mark.parametrize("best_of, results, expected", [
    (1, "A", (1, 1, 0, "finished")),
    (3, "ABABA", (5, 3, 2, "finished")),                 # three wins can only be a best of 5
    (5, "AAA", (5, 3, 0, "finished")),
    (5, "AB", (5, 1, 1, "live")),
])
def test_best_of_one_three_and_five(lec, tmp_path, best_of, results, expected):
    rows = []
    for number, winner in enumerate(results, 1):
        teams = ("G2", "Fnatic") if winner == "A" else ("Fnatic", "G2")
        rows += game_rows(f"G{number}", number, f"2027-01-16 {16 + number}:00:00", *teams)
    competitions.map_label("oracle", "LEC|2027|Winter", lec)
    upload(write_csv(tmp_path / "f.csv", rows), best_of=best_of)
    series = db.one("SELECT * FROM pro_series")
    wins = {series["team_a_id"]: series["wins_a"], series["team_b_id"]: series["wins_b"]}
    assert (series["best_of"], wins[helpers.tid("G2")], wins[helpers.tid("Fnatic")], series["state"]) == expected


def test_a_series_that_turns_out_to_be_longer_gets_its_length_right(lec, tmp_path):
    rows = []
    for number, winner in enumerate("AABBA", 1):
        teams = ("G2", "Fnatic") if winner == "A" else ("Fnatic", "G2")
        rows += game_rows(f"G{number}", number, f"2027-01-16 {16 + number}:00:00", *teams)
    competitions.map_label("oracle", "LEC|2027|Winter", lec)
    upload(write_csv(tmp_path / "three.csv", rows[:36]))             # 2-1: looks like a finished best of 3
    assert db.one("SELECT best_of FROM pro_series")["best_of"] == 3
    ingest.upload(OracleCsv(write_csv(tmp_path / "five.csv", rows)))
    series = db.one("SELECT * FROM pro_series")
    assert (series["best_of"], series["state"], count("pro_games"), count("pro_series")) == (5, "finished", 5, 1)


def test_a_file_that_is_not_a_match_file_is_refused(lec, tmp_path):
    (tmp_path / "quota.csv").write_text("<html>Quota exceeded</html>\n")
    with pytest.raises(base.SourceError, match="no column called"):
        ingest.upload(OracleCsv(str(tmp_path / "quota.csv")))
    (tmp_path / "binary.csv").write_bytes(b"\xff\xfe\x00\x81")
    with pytest.raises(base.SourceError):
        ingest.upload(OracleCsv(str(tmp_path / "binary.csv")))


# ── Two sources for one game ─────────────────────────────────────────────────

def wiki_week_as_file(wiki, tmp_path, **changes):
    """The first match of the recorded week in the CSV's shape, with its own numbers."""
    rows = []
    for number, (winner, loser) in enumerate([("Hanwha Life Esports", "HANJIN BRION")] * 2, 1):
        rows += game_rows(f"OE{number}", number, f"2026-04-01 0{7 + number}:11:00", winner, loser,
                          league="LCK", split="Rounds 1-2", **changes)
    for row in rows:
        row["year"] = "2026"
        if row["position"] != "team":                    # the players of the wiki, in the order of the roles
            game = f"{PAGE}_Week 1_1_{row['game']}"
            link = [r for r in wiki.rows("ScoreboardPlayers", GameId=game, Team=row["teamname"])
                    if base.role(r["IngameRole"]) == base.role(row["position"])][0]["Link"]
            row["playerid"], row["playername"] = f"oe:{link}", leaguepedia.display_name(link)
    return write_csv(tmp_path / "oe.csv", rows)


def test_a_second_source_adds_no_second_game_and_changes_no_number(imported, wiki, tmp_path):
    path = wiki_week_as_file(wiki, tmp_path)
    competitions.map_label("oracle", "LCK|2026|Rounds 1-2", imported)
    ingest.upload(OracleCsv(path))
    competitions.match_same_spelling()
    before = (count("pro_series"), count("pro_games"), count("player_games"), line("Zeus")["kills"])

    [report] = ingest.upload(OracleCsv(path))
    assert report["unknown_players"] == [] and report["problems"] == []
    assert (report["new_games"], report["changed_games"]) == (0, 0)
    assert (count("pro_series"), count("pro_games"), count("player_games"), line("Zeus")["kills"]) == before


def test_the_file_fills_blanks_and_the_source_in_charge_keeps_the_last_word(lck, wiki, tmp_path):
    name_everything(lck)
    wiki.line("Week 1_1_1", "Zeus")["CS"] = ""
    path = wiki_week_as_file(wiki, tmp_path)
    ingest.run(lck, Leaguepedia())
    competitions.map_label("oracle", "LCK|2026|Rounds 1-2", lck)
    ingest.upload(OracleCsv(path))
    competitions.match_same_spelling()
    [report] = ingest.upload(OracleCsv(path))
    assert report["changed_games"] == 1 and line("Zeus")["cs"] == 200 and line("Zeus")["kills"] == 4
    assert ingest.run(lck, Leaguepedia())["changed_games"] == 0       # no going back and forth


def test_the_source_in_charge_takes_over_a_game_the_file_brought_first(lck, wiki, tmp_path):
    name_everything(lck)
    path = wiki_week_as_file(wiki, tmp_path)
    competitions.map_label("oracle", "LCK|2026|Rounds 1-2", lck)
    ingest.upload(OracleCsv(path))
    competitions.match_same_spelling()
    ingest.upload(OracleCsv(path))
    assert line("Zeus")["kills"] == 2

    report = ingest.run(lck, Leaguepedia())
    assert report["problems"] == [] and count("pro_games") == 21 and count("pro_series") == 10
    assert line("Zeus")["kills"] == 4
    assert pro.game(line("Zeus")["game_id"])["source"] == "leaguepedia"
    assert ingest.upload(OracleCsv(path))[0]["changed_games"] == 0 and line("Zeus")["kills"] == 4


def test_a_second_source_cannot_put_a_sixth_player_in_a_team(lck, wiki, tmp_path):
    name_everything(lck)
    ingest.run(lck, Leaguepedia())
    path = wiki_week_as_file(wiki, tmp_path)
    competitions.map_label("oracle", "LCK|2026|Rounds 1-2", lck)
    ingest.upload(OracleCsv(path))
    competitions.match_same_spelling()
    competitions.map_player("oracle", "oe:Zeus", helpers.pid("Bluffing"))       # matched to the wrong person

    [report] = ingest.upload(OracleCsv(path))
    assert line("Bluffing") is None and count("player_games") == 210
    assert any("five others" in text for text in report["problems"])


def test_either_side_of_midnight_is_still_one_series(imported, wiki, tmp_path):
    """The fixture list says 23:30 local. The file's only game started after midnight."""
    later = {**wiki.match(10), "MatchId": f"{PAGE}_Week 2_1", "Team1": "T1", "Team2": "Gen.G",
             "DateTime UTC": "2026-04-11 14:30:00", "Winner": "", "Team1Score": "", "Team2Score": ""}
    wiki.tables["MatchSchedule"].append(later)
    ingest.schedule(imported, Leaguepedia())
    rows = game_rows("N1", 1, "2026-04-11 15:20:00", "T1", "Gen.G", league="LCK", split="Rounds 1-2")
    for row in rows:
        row["year"] = "2026"
    competitions.map_label("oracle", "LCK|2026|Rounds 1-2", imported)
    competitions.map_team("oracle", "T1", helpers.tid("T1"))
    competitions.map_team("oracle", "Gen.G", helpers.tid("Gen.G"))
    upload(write_csv(tmp_path / "night.csv", rows))
    series = db.one("SELECT * FROM pro_series WHERE match_date >= '2026-04-11'")
    assert count("pro_series") == 11 and series["match_date"] == "2026-04-11"      # not a twelfth
    assert db.one("SELECT COUNT(*) AS n FROM pro_games WHERE series_id = ?", (series["id"],))["n"] == 1


# ── Small things ─────────────────────────────────────────────────────────────

def test_competitions_are_checked(empty):
    with pytest.raises(competitions.CompetitionError, match="time zone"):
        competitions.add("MSI", 2027, "Main event", "MSI", "International", "Seoul")
    with pytest.raises(competitions.CompetitionError, match="before the first"):
        competitions.add("MSI", 2027, "Main event", "MSI", "International", "UTC",
                         starts_on="2027-07-01", ends_on="2027-06-01")
    number = competitions.add("MSI", 2027, "Main event", "MSI", "International", "UTC", kind="international")
    with pytest.raises(competitions.CompetitionError, match="already"):
        competitions.add("MSI", 2027, "Main event", "MSI", "International", "UTC")
    with pytest.raises(competitions.CompetitionError):
        competitions.map_label("leaguepedia", "x", 999)

    competitions.map_label("leaguepedia", "2027 Mid-Season Invitational", number)
    competitions.map_label("oracle", "MSI|2027|", number)
    assert pro.main_source(number) == "leaguepedia"
    competitions.set_main("oracle", "MSI|2027|")
    assert pro.main_source(number) == "oracle"
    competitions.unmap_label("oracle", "MSI|2027|")
    assert pro.main_source(number) is None


def test_the_new_files_name_the_league(imported):
    for path in ("database/pro.py", "services/ingest.py", "services/competitions.py"):
        with open(os.path.join(PROJECT, path), encoding="utf-8") as f:
            assert helpers.unsafe_sql(f.read(), helpers.league_tables()) == [], path
