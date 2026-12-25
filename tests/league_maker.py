"""A league of any size, with points as the test wants them. For the matchups, the playoffs and the pages that
read them. It needs the `site` or `app` fixture.

    make_league_of(5, playoffs=4)          league 7: five teams 700 to 704, nine weeks from Monday 5 April 2027
    play(1, {700: 120.5, 701: 99})         week 1 is over with these points, and closed

Everybody has a person: user 700 has team 700 and is the commissioner, user 701 has team 701, and so on.
"""

import json
from datetime import date, timedelta

from database import connection as db
from services import matchups, rules, weeks
from tests import website
from tests.helpers import NOW, fixture, pid

LEAGUE = 7
MONDAY = date(2027, 4, 5)


def make_league_of(teams, playoffs=0, number_of_weeks=9, points=False, draw=True, status="active", **changes):
    """One series is played every Wednesday at 08:00 UTC. Rosters lock ten hours earlier."""
    season = {"format": "points" if points else "h2h"}
    league_rules = rules.make("Usual", season=season, playoffs={"teams": playoffs}, trades={"veto_votes": 0}, **changes)
    db.query("INSERT INTO leagues (id, name, season_label, max_teams, created_at) VALUES (?, 'Seven', '2027', 13, ?)",
             (LEAGUE, NOW))
    db.query("INSERT INTO league_competitions (league_id, competition_id, position) VALUES (?, 2, 1)", (LEAGUE,))
    db.query("INSERT INTO league_rules (league_id, applies_from, rules_json) VALUES (?, '0001-01-01', ?)",
             (LEAGUE, json.dumps(league_rules)))
    for team in range(700, 700 + teams):
        website.add_person(team, f"Manager {team}")
        db.query("INSERT INTO fantasy_teams (id, league_id, name) VALUES (?, ?, ?)", (team, LEAGUE, f"Team {team}"))
        website.join(LEAGUE, team, "manager" if team > 700 else "commissioner", team)
    for number in range(1, number_of_weeks + 1):
        first = monday_of(number)
        db.query("INSERT INTO fantasy_weeks (league_id, week_no, label, starts_on, ends_on) VALUES (?, ?, ?, ?, ?)",
                 (LEAGUE, number, f"Week {number}", str(first), str(first + timedelta(days=6))))
        fixture(match_day(number))
    weeks.set_locks(LEAGUE, NOW)
    db.query("UPDATE leagues SET status = ? WHERE id = ?", (status, LEAGUE))
    if draw:
        matchups.draw(LEAGUE)


def monday_of(week_no):
    return MONDAY + timedelta(days=7 * (week_no - 1))


def match_day(week_no):
    return str(monday_of(week_no) + timedelta(days=2))


def give_points(week_no, points):
    """These points for the week, in the place of what was there."""
    for team, number in points.items():
        db.query("""INSERT INTO scores (league_id, match_date, fantasy_team_id, slot, player_id, games, points)
                    VALUES (?, ?, ?, 'Mid', ?, 2, ?)
                    ON CONFLICT DO UPDATE SET points = excluded.points""",
                 (LEAGUE, match_day(week_no), team, pid("Chovy"), number))


def play(week_no, points):
    """The week is over: points for everybody, and closed on the Monday after it."""
    db.query("UPDATE pro_series SET state = 'finished' WHERE competition_id = 2 AND match_date = ?", (match_day(week_no),))
    give_points(week_no, points)
    weeks.close(LEAGUE, week_no, f"{monday_of(week_no + 1)}T00:05:00Z", user_id=700)


def by_strength(teams):
    """Team 700 always gets the most points, then 701, and so on."""
    return {team: 200.0 - 10 * (team - 700) for team in range(700, 700 + teams)}


def playoff_rows(columns="home_team_id, away_team_id, winner_team_id"):
    return [tuple(row) for row in db.query(
        f"SELECT {columns} FROM matchups WHERE league_id = ? AND kind = 'playoff' ORDER BY round_no, id", (LEAGUE,))]


def champion():
    return db.one("SELECT champion_team_id FROM leagues WHERE id = ?", (LEAGUE,))[0]
