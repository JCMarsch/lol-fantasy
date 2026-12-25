"""The pro matches of a week, who of yours plays in them, and every game of one series."""

from datetime import timedelta

from flask import abort, g, render_template, request

import clock
from blueprints._league import league_blueprint
from blueprints._reading import clock_time, face, my_season, progress, reader_day
from database import corrections, screens
from helpers import day, kit
from services import rules, week_facts

bp = league_blueprint("matches", __name__)


@bp.get("/matches")
def index():
    """One week, this one unless the address says ?week=5. Without weeks: what is played around today."""
    season = my_season()
    wanted = request.args.get("week", type=int)
    week = week_facts.week_at(season, wanted) if wanted is not None else _usual_week(season)
    if wanted is not None and not week:
        abort(404)
    matches = week["matches"] if week else _around_today()
    people = _people(season, week)
    days = {}
    for match in sorted(matches, key=lambda one: (reader_day(one), one["starts_at"] or "")):
        days.setdefault(reader_day(match), []).append({
            **match, "time": clock_time(match["starts_at"]), "has_result": match["state"] == "finished",
            "people": [{**side, "names": names} for side in people if (names := side["in"].get(match["id"]))]})
    competitions = screens.competitions(g.league["id"])
    return render_template(
        "matches/index.html", season=season, week=week, days=[(day(one), days[one]) for one in days],
        progress=progress(week) if week else "", people=people, champion=face(season["me"]), tables=_pro_tables(competitions),
        title=f"{competitions[0]['code']} matches" if len(competitions) == 1 else "Pro matches",
        several=len(competitions) > 1, lengths=sorted({match["best_of"] for match in matches}))


def _usual_week(season):
    return week_facts.current_week(season) or (season["weeks"][-1] if season["weeks"] else None)


def _around_today():
    today = clock.today_utc()
    found = screens.matches(g.league["id"], str(today - timedelta(days=7)), str(today + timedelta(days=14)))
    return [dict(match) for match in found]


def _people(season, week):
    """You, and your opponent of this week: [{"who", "kit", "in": {series id: [names]}}]"""
    if not week or not season["me"]:
        return []
    teams = [season["me"]]
    matchup = week_facts.matchup_of(season, week["week_no"], season["me"])
    if matchup:
        teams += [matchup[one] for one in ("home_team_id", "away_team_id") if matchup[one] not in (None, season["me"])]
    everybody = week_facts.line_ups(season, week)
    found = []
    for team_id in teams:
        side = week_facts.side(season, week, everybody, team_id)
        week_facts.add_games(season, week, side)
        found.append({"who": side["who"], "kit": kit(team_id), "in": _names_by_series(side)})
    return found


def _names_by_series(side):
    """Who has played in a series, and who is still to play in it."""
    found = {}
    for slot in side["slots"]:
        for player in slot["players"]:
            played = [line["series_id"] for line in player["lines"] if "series_id" in line]
            for series_id in dict.fromkeys(played + [match["id"] for match in player["upcoming"]]):
                found.setdefault(series_id, []).append(player["name"])
    return found


# ── The pro teams' own tables ────────────────────────────────────────────────

def _pro_tables(competitions):
    """One table for each competition and each group in it. More series won comes first, then more games."""
    results = screens.last_results(g.league["id"])
    tables = {}
    for team in screens.pro_teams(g.league["id"]):
        row = {**team, "won": 0, "lost": 0, "drawn": 0, "games_won": 0, "games_lost": 0}
        for one in results:
            if one["competition_id"] == team["competition_id"] and team["pro_team_id"] in (one["team_a_id"], one["team_b_id"]):
                _count(row, one)
        tables.setdefault((team["competition_id"], team["group_name"]), []).append(row)
    names = {one["id"]: one["code"] for one in competitions}
    found = []
    for (competition_id, group), rows in tables.items():
        rows.sort(key=lambda row: (-row["won"], row["lost"], row["games_lost"] - row["games_won"], row["name"]))
        found.append({"title": f"{names[competition_id]} table" + (f", {group}" if group else ""), "rows": rows})
    return found


def _count(row, series):
    ours, theirs = series["wins_a"], series["wins_b"]
    if series["team_b_id"] == row["pro_team_id"]:
        ours, theirs = theirs, ours
    row["won"] += ours > theirs
    row["lost"] += ours < theirs
    row["drawn"] += ours == theirs                       # a best of two can end level
    row["games_won"] += ours
    row["games_lost"] += theirs


# ── One series ───────────────────────────────────────────────────────────────

@bp.get("/matches/<int:series_id>")
def series(series_id):
    match = screens.match(g.league["id"], series_id)
    if not match or match["state"] == "cancelled":
        abort(404)
    names = {team["id"]: team["name"] for team in g.teams}
    week_rules = rules.for_day(g.league["id"], match["match_date"]) if screens.has_rules(g.league["id"]) else None
    games = {}
    for row in screens.player_games(g.league["id"], series_id):
        line = {**row, "owner": names.get(row["fantasy_team_id"]), "points": week_facts.points_of_game(row, match, week_rules)}
        game = games.setdefault(row["game_no"], {"number": row["game_no"], "minutes": row["minutes"], "teams": {}})
        game["teams"].setdefault(row["pro_team_id"], []).append(line)
    return render_template("matches/series.html", match=match, winners_by_hand=corrections.winners_in(series_id), games=list(games.values()), time=clock_time(match["starts_at"]),
                           day=day(reader_day(match)), per_series=bool(week_rules) and week_rules["season"]["series"] == "per_series")
