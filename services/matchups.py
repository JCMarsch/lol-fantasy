"""Matchup results and the table. Who plays whom is worked out in schedule.py."""

from database import connection as db
from services import rules


def draw(league_id):
    """Fill the season's matchups from schedule.fixtures()."""
    raise NotImplementedError("Matchups are drawn in release 2 (package B).")


# ── Results ──────────────────────────────────────────────────────────────────

def write_results(league_id, day):
    """Points and winner for the closed week that contains `day`. Does nothing while the week is open."""
    week = db.one("""SELECT week_no FROM fantasy_weeks
                     WHERE league_id = ? AND ? BETWEEN starts_on AND ends_on AND finalised_at IS NOT NULL""",
                  (league_id, day))
    if not week:
        return
    rows = db.query("SELECT * FROM week_points WHERE league_id = ? AND week_no = ?", (league_id, week["week_no"]))
    points = {row["fantasy_team_id"]: row["points"] for row in rows}

    for matchup in db.query("""SELECT * FROM matchups
                               WHERE league_id = ? AND week_no = ?
                                 AND home_team_id IS NOT NULL AND away_team_id IS NOT NULL""",
                            (league_id, week["week_no"])):
        home = points.get(matchup["home_team_id"], 0)
        away = points.get(matchup["away_team_id"], 0)
        db.query("""UPDATE matchups SET home_points = ?, away_points = ?, winner_team_id = ?, is_final = 1
                    WHERE league_id = ? AND id = ?""",
                 (home, away, _winner(matchup, home, away), league_id, matchup["id"]))


def _winner(matchup, home, away):
    """The winning team, or None for a draw. In the playoffs a tie goes to the better seed."""
    if home > away:
        return matchup["home_team_id"]
    if away > home:
        return matchup["away_team_id"]
    if matchup["kind"] == "playoff":
        home_is_better = (matchup["home_seed"] or 0) <= (matchup["away_seed"] or 0)
        return matchup["home_team_id"] if home_is_better else matchup["away_team_id"]
    return None


# ── The table ────────────────────────────────────────────────────────────────

def standings(league_id):
    """The table, best team first. One dict per team:
    team_id, name, won, drawn, lost, points, win_share, per_week

    Running table: by points. Matchups: by share of matchups won (a draw is half a win), then by
    points per matchup, so a team that has had its bye is not punished for playing one fewer.
    """
    table = {}
    for team in db.query("SELECT id, name FROM fantasy_teams WHERE league_id = ?", (league_id,)):
        table[team["id"]] = {"team_id": team["id"], "name": team["name"], "won": 0, "drawn": 0, "lost": 0,
                             "points": 0.0, "win_share": 0, "per_week": 0}
    _add_points(league_id, table)
    _add_matchups(league_id, table)

    if rules.for_day(league_id, "9999-12-31")["season"]["format"] == "points":
        return sorted(table.values(), key=lambda team: (-team["points"], team["name"]))
    return sorted(table.values(), key=lambda team: (-team["win_share"], -team["per_week"], team["name"]))


def _add_points(league_id, table):
    for row in db.query("""SELECT fantasy_team_id, SUM(points) AS total FROM week_points
                           WHERE league_id = ? GROUP BY fantasy_team_id""", (league_id,)):
        table[row["fantasy_team_id"]]["points"] = round(row["total"], 2)


def _add_matchups(league_id, table):
    scored = dict.fromkeys(table, 0.0)                   # points in matchups only, so not in a bye week
    for m in db.query("SELECT * FROM matchups WHERE league_id = ? AND is_final = 1 AND kind = 'regular'",
                      (league_id,)):
        for team_id, points in ((m["home_team_id"], m["home_points"]), (m["away_team_id"], m["away_points"])):
            if m["winner_team_id"] is None:
                table[team_id]["drawn"] += 1
            elif m["winner_team_id"] == team_id:
                table[team_id]["won"] += 1
            else:
                table[team_id]["lost"] += 1
            scored[team_id] += points

    for team_id, team in table.items():
        played = team["won"] + team["drawn"] + team["lost"]
        if played:
            team["win_share"] = round((team["won"] + team["drawn"] / 2) / played, 4)
            team["per_week"] = round(scored[team_id] / played, 2)
