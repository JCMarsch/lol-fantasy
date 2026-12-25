"""The whole road, from what a source writes to a closed week, with only the jobs at work.

First with the recorded week of the LCK from Leaguepedia, played day by day: a result that comes late, a line
that is corrected after the week has closed, a match that is postponed to the next week and one that is
cancelled. Then the same with an invented LEC week in Oracle's Elixir's columns, uploaded by hand.

The expected points are added up here from the source's own rows, without the app's code.
"""

import copy
import json

import pytest

from database import connection as db
from database import site
from integrations import leaguepedia
from integrations.oracle_csv import OracleCsv
from services import competitions, ingest, jobs, matchups, rosters, rules, weeks
from tests import helpers
from tests.helpers import pid, player, pro_team
from tests.test_jobs import at  # noqa: F401
from tests.test_pro_data import PAGE, empty, game_rows, lck, lec, name_everything, wiki, write_csv  # noqa: F401

SHAPE = rules.SHAPES["Full (5 roles, Flex, pro team)"]


def make_league(competition_id, league_id, first_team, second_team, day):
    """A running league with matchups and two teams, "first" and "second". The rosters are lists of items."""
    db.query("INSERT INTO leagues (id, name, season_label, max_teams, created_at) VALUES (?, ?, 'x', 8, '2026-01-01T00:00:00Z')",
             (league_id, f"League {league_id}"))
    db.query("INSERT INTO league_competitions (league_id, competition_id, position) VALUES (?, ?, 1)", (league_id, competition_id))
    helpers.set_rules(league_id, rules.make("Usual", season={"roster": SHAPE}, playoffs={"teams": 0}, trades={"veto_votes": 0}))
    for number, items in enumerate((first_team, second_team)):
        team_id = league_id * 100 + number
        db.query("INSERT INTO fantasy_teams (id, league_id, name, waiver_rank) VALUES (?, ?, ?, ?)",
                 (team_id, league_id, ("first", "second")[number], number + 1))
        rosters.change(league_id, SHAPE, {team_id: ([], items)}, day, "draft")
    db.query("UPDATE leagues SET status = 'active' WHERE id = ?", (league_id,))


def week(league_id, week_no):
    return dict(db.one("SELECT * FROM fantasy_weeks WHERE league_id = ? AND week_no = ?", (league_id, week_no)))


def result(league_id, week_no):
    """{team: points} and the winner's team id of the only matchup of that week. None while it is open."""
    row = db.one("SELECT * FROM matchups WHERE league_id = ? AND week_no = ?", (league_id, week_no))
    if not row["is_final"]:
        return None
    return {row["home_team_id"]: row["home_points"], row["away_team_id"]: row["away_points"]}, row["winner_team_id"]


def the_jobs_run():
    jobs.run_due()
    assert site.last_run("league_work")["status"] == "ok", site.last_run("league_work")["detail"]


# ── Leaguepedia, day by day ──────────────────────────────────────────────────

class Season:
    """The recorded matches as the wiki shows them before they are played. play() brings the real result back."""

    def __init__(self, wiki):
        self.wiki, self.recorded = wiki, copy.deepcopy(wiki.tables)
        for match in wiki.tables["MatchSchedule"]:
            match.update(Winner="", Team1Score="", Team2Score="")
        wiki.tables["ScoreboardGames"], wiki.tables["ScoreboardPlayers"] = [], []

    def result(self, number):
        [real] = [row for row in self.recorded["MatchSchedule"] if row["MatchId"] == f"{PAGE}_Week 1_{number}"]
        self.wiki.match(number).update({key: real[key] for key in ("Winner", "Team1Score", "Team2Score")})

    def statistics(self, number):
        for table in ("ScoreboardGames", "ScoreboardPlayers"):
            self.wiki.tables[table] += [copy.deepcopy(row) for row in self.recorded[table]
                                        if row["GameId"].startswith(f"{PAGE}_Week 1_{number}_")]

    def play(self, *numbers):
        for number in numbers:
            self.result(number)
            self.statistics(number)

    def points(self, names, pro_team_name, matches):
        """What these players and this pro team made in these matches, from the rows of the wiki as they are now."""
        total = 0
        for number in matches:
            match = self.wiki.match(number)
            games = int(match["Team1Score"]) + int(match["Team2Score"])
            share = 2 / games                            # a 2-1 pays like a 2-0
            ours = [row for row in self.wiki.tables["ScoreboardPlayers"] if row["GameId"].startswith(f"{PAGE}_Week 1_{number}_")]
            for row in ours:
                if leaguepedia.display_name(row["Link"]) in names:
                    total += share * (3 * int(row["Kills"]) - int(row["Deaths"]) + 1.5 * int(row["Assists"])
                                      + int(row["CS"]) / 20 + 2 * (row["PlayerWin"] == "Yes"))
            nobody_died = False
            for game in self.wiki.tables["ScoreboardGames"]:
                if game["MatchId"] == match["MatchId"] and pro_team_name in (game["Team1"], game["Team2"]):
                    side = "1" if game["Team1"] == pro_team_name else "2"
                    total += share * (5 * (game["WinTeam"] == pro_team_name) + int(game[f"Team{side}Barons"])
                                      + int(game[f"Team{side}Dragons"]))
                    deaths = [int(row["Deaths"]) for row in ours if row["GameId"] == game["GameId"] and row["Team"] == pro_team_name]
                    nobody_died = nobody_died or sum(deaths) == 0
            total += 5 * nobody_died                     # once for the match, however many games it was
        return total


FIRST = (["Zeus", "Canyon", "Faker"], "KT Rolster")
SECOND = (["Doran", "Cuzz", "Zeka"], "Hanwha Life Esports")


@pytest.fixture
def spring(lck, wiki, at):
    """The day before the season, with two matches of the week after. The names are known from the preseason."""
    name_everything(lck)
    db.query("UPDATE competitions SET lolesports_league_id = NULL")
    assert db.one("SELECT COUNT(*) AS n FROM pro_series")["n"] == 0
    season = Season(wiki)
    for number, first, second, moment in ((11, "T1", "Gen.G", "2026-04-08 08:00:00"),
                                          (12, "KT Rolster", "Dplus Kia", "2026-04-09 08:00:00")):
        wiki.tables["MatchSchedule"].append({**wiki.match(1), "MatchId": f"{PAGE}_Week 1_{number}", "Team1": first,
                                             "Team2": second, "DateTime UTC": moment})
    at("2026-03-29T09:00:00Z")
    jobs.run("results", lck)                             # the site admin fetches the new competition
    first, second = ([player(name) for name in names] + [pro_team(team)] for names, team in (FIRST, SECOND))
    for league_id in (2, 3):
        make_league(lck, league_id, first, second, "2026-03-30")
    at("2026-03-29T18:00:00Z")
    the_jobs_run()                                       # the weeks and who plays whom come from the fixture list
    return season


def expected(season, matches):
    return {200: season.points(*FIRST, matches), 201: season.points(*SECOND, matches)}


def check_result(season, week_no, matches):
    """The stored result of this week in both leagues against our own sums."""
    ours = expected(season, matches)
    for league_id in (2, 3):
        points, winner = result(league_id, week_no)
        assert {team_id % 100: value for team_id, value in points.items()} == \
            pytest.approx({team_id % 100: value for team_id, value in ours.items()}, abs=0.02)
        assert winner % 100 == max(ours, key=ours.get) % 100
    return ours


def test_from_the_wiki_to_two_closed_weeks(spring, wiki, at):
    season = spring
    assert (week(2, 1)["starts_on"], week(2, 2)["ends_on"]) == ("2026-03-30", "2026-04-12")
    assert week(2, 1)["locks_at"] == "2026-03-31T22:00:00Z" and result(2, 1) is None

    # Wednesday to Friday. The statistics of T1 v KT are late: the wiki only has the result.
    season.play(1)
    season.result(2)
    at("2026-04-01T13:00:00Z")
    the_jobs_run()
    assert db.one("SELECT points FROM scores WHERE league_id = 2 AND player_id = ?", (pid("Zeus"),))["points"] > 0
    assert not db.one("SELECT 1 FROM scores WHERE league_id = 2 AND player_id = ?", (pid("Faker"),))
    season.play(3, 4, 5, 6)

    # Gen.G v BNK (Sunday) is postponed to the next week, Nongshim v DN is struck off.
    wiki.match(10)["DateTime UTC"] = "2026-04-10 08:00:00"
    wiki.match(9)["IsNullified"] = "1"
    at("2026-04-03T14:00:00Z")
    the_jobs_run()
    states = {row["match_date"]: row["state"] for row in db.query("SELECT * FROM pro_series WHERE match_date >= '2026-04-05'")}
    assert states == {"2026-04-05": "cancelled", "2026-04-08": "scheduled", "2026-04-09": "scheduled", "2026-04-10": "scheduled"}

    # Monday. Everything else is there, but the week waits for the late statistics.
    season.play(7, 8)
    at("2026-04-06T09:00:00Z")
    the_jobs_run()
    assert weeks.missing(2, 1) == ["T1 v KT Rolster (2026-04-01): 0 of 2 games have stats"]
    assert result(2, 1) is None and result(3, 1) is None

    season.statistics(2)                                 # they arrive, and the same round closes the week.
    at("2026-04-07T09:01:00Z")                           # after a few days it only asks once a day
    the_jobs_run()
    before = check_result(season, 1, [1, 2, 3, 4, 5, 6, 7, 8])
    assert week(2, 1)["finalised_at"] and week(3, 1)["finalised_at"] and not week(2, 2)["finalised_at"]

    # On Wednesday the wiki corrects one line, and the other team has won after all.
    loser = min(before, key=before.get)
    name = {200: "Zeus", 201: "Zeka"}[loser]
    wiki.line("Week 1_1_1", name)["Kills"] = "40"
    at("2026-04-08T09:02:00Z")
    the_jobs_run()
    after = check_result(season, 1, [1, 2, 3, 4, 5, 6, 7, 8])
    assert max(after, key=after.get) == loser
    table = {team["team_id"]: (team["won"], team["lost"]) for team in matchups.standings(2)}
    assert table == {loser: (1, 0), 401 - loser: (0, 1)}

    # The next week has the postponed match. The two others are played like matches 2 and 3 of the recording.
    season.play(10)
    for number, like in ((11, 7), (12, 2)):
        play_like(season, number, like)
    at("2026-04-13T09:32:00Z")
    the_jobs_run()
    assert week(2, 2)["finalised_at"]
    check_result(season, 2, [10, 11, 12])
    check_result(season, 1, [1, 2, 3, 4, 5, 6, 7, 8])


def play_like(season, number, like):
    """An invented result: the statistics of a recorded match, with the teams and players of this one."""
    match = season.wiki.match(number)
    old = next(row for row in season.recorded["MatchSchedule"] if row["MatchId"] == f"{PAGE}_Week 1_{like}")
    teams = {old["Team1"]: match["Team1"], old["Team2"]: match["Team2"]}
    match.update({key: old[key] for key in ("Winner", "Team1Score", "Team2Score")})
    players = {}                                         # (team, role) -> who plays there, from the recording
    for row in season.recorded["ScoreboardPlayers"]:
        players[row["Team"], row["IngameRole"]] = row["Link"]
    for table in ("ScoreboardGames", "ScoreboardPlayers"):
        for row in season.recorded[table]:
            if not row["GameId"].startswith(f"{PAGE}_Week 1_{like}_"):
                continue
            new = {**row, "GameId": row["GameId"].replace(f"Week 1_{like}_", f"Week 1_{number}_")}
            for key in ("Team1", "Team2", "WinTeam", "Team"):
                if key in new:
                    new[key] = teams[new[key]]
            if "MatchId" in new:
                new["MatchId"] = match["MatchId"]
            if "Link" in new:
                new["Link"] = players[new["Team"], new["IngameRole"]]
            season.wiki.tables[table].append(new)


def test_a_match_that_is_cancelled_after_part_of_it_was_played_stops_counting(spring, wiki, at):
    season = spring
    season.play(*range(1, 11))
    at("2026-04-06T09:00:00Z")
    the_jobs_run()
    check_result(season, 1, range(1, 11))
    wiki.match(1)["IsNullified"] = "1"                   # struck off afterwards: it counts for nobody
    at("2026-04-07T09:01:00Z")
    the_jobs_run()
    check_result(season, 1, range(2, 11))


def test_the_same_road_twice_gives_the_same(spring, at):
    spring.play(*range(1, 11))
    at("2026-04-06T09:00:00Z")
    the_jobs_run()

    def stored():
        return {table: [tuple(row) for row in db.query(f"SELECT * FROM {table}")]
                for table in ("pro_series", "pro_games", "player_games", "team_games", "scores", "matchups", "fantasy_weeks")}
    before = stored()
    assert jobs.run("results") and jobs.run("results")
    assert stored() == before


# ── Oracle's Elixir, uploaded by hand ────────────────────────────────────────

LEC_FIRST, LEC_SECOND = ["G2 top", "Fnatic mid"], ["Fnatic top", "KOI mid"]


def upload(tmp_path, rows):
    """What the site admin does: send the file, and the jobs do the rest."""
    for row in rows:
        row["year"] = "2027"
    ingest.upload(OracleCsv(write_csv(tmp_path / "file.csv", rows)))
    jobs.run("league_work")


def lec_points(rows, names, last_day):
    """From the rows of the file. Every series here is a 2-0, so every game counts in full."""
    return sum(3 * row["kills"] - row["deaths"] + 1.5 * row["assists"] + row["total cs"] / 20 + 2 * row["result"]
               for row in rows if row.get("playername") in names and row["date"] <= last_day)


def both(rows, last_day):
    return {200: lec_points(rows, LEC_FIRST, last_day), 201: lec_points(rows, LEC_SECOND, last_day)}


def series(key, day, winner, loser):
    return (game_rows(f"{key}1", 1, f"{day} 17:00:00", winner, loser) + game_rows(f"{key}2", 2, f"{day} 18:00:00", winner, loser))


def test_from_uploaded_files_to_a_closed_week(lec, tmp_path, at):
    """There is no fixture list here, so the commissioner has typed the weeks."""
    competitions.map_label("oracle", "LEC|2027|Winter", lec)
    at("2027-01-10T09:00:00Z")
    old_file = series("P", "2027-01-08", "G2", "Fnatic") + series("Q", "2027-01-08", "KOI", "Fnatic")
    ingest.upload(OracleCsv(write_csv(tmp_path / "preseason.csv", old_file)))
    competitions.add_the_new_ones()
    ingest.upload(OracleCsv(str(tmp_path / "preseason.csv")))        # again, now that the names are known
    make_league(lec, 2, [player(name) for name in LEC_FIRST], [player(name) for name in LEC_SECOND], "2027-01-11")
    weeks.add(2, "Week 1", "2027-01-11", "2027-01-17", "2027-01-10T09:00:00Z")
    weeks.add(2, "Week 2", "2027-01-18", "2027-01-24", "2027-01-10T09:00:00Z")
    the_jobs_run()
    assert result(2, 1) is None

    rows = series("A", "2027-01-16", "G2", "Fnatic")
    at("2027-01-16T20:00:00Z")
    upload(tmp_path, rows[:12])                          # one game so far: the series is not over
    assert db.one("SELECT state FROM pro_series WHERE match_date = '2027-01-16'")["state"] == "live"
    at("2027-01-18T09:00:00Z")
    jobs.run("league_work")
    assert result(2, 1) is None and "has not finished" in weeks.missing(2, 1)[0]
    upload(tmp_path, rows)                               # the second game
    assert result(2, 1)[0] == pytest.approx(both(rows, "2027-01-17"))

    # A match of Sunday was not in that file. It comes late, with a corrected line in the one before.
    rows += series("B", "2027-01-17", "KOI", "Fnatic") + series("C", "2027-01-19", "KOI", "G2")
    next(row for row in rows if row["gameid"] == "A1" and row.get("playername") == "Fnatic top")["kills"] = 30
    at("2027-01-19T21:00:00Z")
    upload(tmp_path, rows)
    points, winner = result(2, 1)
    assert points == pytest.approx(both(rows, "2027-01-18"))
    assert winner == 201 and result(2, 2) is None

    at("2027-01-25T09:00:00Z")
    jobs.run("league_work")
    points, _ = result(2, 2)                             # only the match of the 19th
    everything = both(rows, "9999")
    assert points == pytest.approx({team: everything[team] - result(2, 1)[0][team] for team in points})
    assert json.loads(site.setting("ingest:%d:oracle:results" % lec))["problems"] == []


def test_statistics_from_a_file_close_a_week_of_the_wiki(spring, wiki, at, tmp_path):
    """Leaguepedia has the results but no statistics. The site admin uploads a file, and the names are matched."""
    season = spring
    season.play(1, 2, 3, 4, 5, 6, 7, 8, 10)
    season.result(9)
    at("2026-04-06T09:00:00Z")
    the_jobs_run()
    assert weeks.missing(2, 1) == ["Nongshim RedForce v DN SOOPers (2026-04-05): 0 of 2 games have stats"]

    roles = {"Top": "top", "Jungle": "jng", "Mid": "mid", "Bot": "bot", "Support": "sup"}
    rows = []
    for number in (1, 2):
        game = {"gameid": f"OE{number}", "league": "LCK", "year": "2026", "split": "Rounds 1-2", "game": number,
                "date": f"2026-04-05 0{7 + number}:11:00", "gamelength": 1900}
        for line in season.recorded["ScoreboardPlayers"]:
            if line["GameId"] == f"{PAGE}_Week 1_9_{number}":
                rows.append({**game, "position": roles[line["IngameRole"]], "playername": line["Link"],
                             "playerid": f"oe:{line['Link']}", "teamname": line["Team"], "champion": line["Champion"],
                             "result": int(line["PlayerWin"] == "Yes"), "kills": line["Kills"], "deaths": line["Deaths"],
                             "assists": line["Assists"], "total cs": line["CS"]})
        for team, won in (("Nongshim RedForce", 1), ("DN SOOPers", 0)):
            rows.append({**game, "position": "team", "teamname": team, "result": won, "barons": 1, "dragons": 2})
    competitions.map_label("oracle", "LCK|2026|Rounds 1-2", 1)
    path = write_csv(tmp_path / "oe.csv", rows)
    ingest.upload(OracleCsv(path))
    competitions.match_same_spelling()
    [report] = ingest.upload(OracleCsv(path))
    assert report["new_games"] == 2, report
    jobs.run("league_work")
    check_result(season, 1, [1, 2, 3, 4, 5, 6, 7, 8, 10])      # match 9 decides nothing: nobody has a player in it
    assert week(2, 1)["finalised_at"]
