"""Expected points. Every page and the draft use this file, so they can never show two different numbers.

    for_items(league_id, items, day)                 expected points in one game: {item: 17.8}
    details(league_id, items, day)                   the same, with what it is based on
    still_to_come(league_id, items, first, last)     expected points of the matches not counted yet in those days
    points_of_a_move(league_id, items, situation)    the same for a move made now: only what it still counts for

How it works:
  1. Take his last 20 games from before `day` and count them with this league's own rules.
  2. Mix in the average of his role, as if it were 4 more games. With 20 games that changes little.
     With 1 game it changes a lot, and with none the role average is all there is.
  3. Move it a little up or down for how likely his pro team is to win.

items = ("player", 7) or ("team", 3), as in services/rosters.py.
"""

from collections import defaultdict

from database import connection as db
from database import projections as stored
from services import rules, scoring

LAST_GAMES = 20              # older games say little about how somebody plays now
ROLE_GAMES = 4               # the role average weighs as much as this many games of his own
SURE_AFTER = 8               # from this many games on we call it a good guide
ROUGH_AFTER = 3              # and from this many a rough one

# How many games a match takes on average. A best of 3 ends 2-0 a little more often than 2-1.
USUAL_GAMES = {1: 1, 2: 2, 3: 2.4, 5: 3.9, 7: 5.5}


# ── What the other files call ────────────────────────────────────────────────

def for_items(league_id, items, day):
    """{item: expected points in one game}. None if no game has been stored to compare with."""
    return {item: facts["points"] for item, facts in details(league_id, items, day).items()}


def details(league_id, items, day):
    """What the number is based on, per item:

    points   expected points in one game, or None
    average  what he really made per game in the games used, or None
    last     his last 5 games in points, the newest at the end
    games    how many of his own games were used, 20 at most
    sure     'good', 'rough' or 'guess', see sure_text()
    """
    form = _read_form(league_id, day)
    found = {}
    for item in items:
        games = form["games"].get(item, [])
        points = _per_game(form, item, _strength(form, _team_of(form, item)))
        found[item] = {
            "points": None if points is None else round(points, 2),
            "average": round(_mean([game["points"] for game in games]), 2) if games else None,
            "last": [game["points"] for game in reversed(games[:5])],
            "games": len(games),
            "sure": _sure(len(games)),
        }
    return found


def still_to_come(league_id, items, first_day, last_day, matches_from=None):
    """{item: expected points of the matches of these days that are not counted yet}. 0 if there are none.
    A match that is over still belongs to them until its statistics have arrived.

    Projected final of a week = the points so far + this. Only games from before the first day are
    used, so during the week the number changes because matches end and for no other reason.

    matches_from = leave out the matches before this day, for somebody who joins in the middle of the week.
    """
    with db.reading():
        form = _read_form(league_id, first_day)
        mode = rules.for_day(league_id, first_day)["season"]["series"]
        matches = stored.matches_to_come(league_id, matches_from or first_day, last_day)
        line_ups = stored.line_ups(league_id)

    totals = {}
    for item in items:
        total = 0
        for match in matches:
            kind, number = item
            team_id = number if kind == "team" else line_ups.get((match["competition_id"], number))
            if team_id is None or team_id not in (match["team_a_id"], match["team_b_id"]):
                continue
            other_id = match["team_b_id"] if team_id == match["team_a_id"] else match["team_a_id"]
            total += games_left(mode, match["best_of"], match["played"]) \
                * (_per_game(form, item, _chance(form, team_id, other_id)) or 0)
        totals[item] = round(total, 1)
    return totals


def points_of_a_move(league_id, items, situation):
    """{item: expected points in the week that a move made now counts for}. situation = as services/moves.py gives it,
    with a week. In a league without a weekly lock the week may be half over: its matches before the move do not count."""
    week = situation["week"]
    return still_to_come(league_id, items, week["starts_on"], week["ends_on"], first_day_of_a_move(situation))


def first_day_of_a_move(situation):
    """The first day of that week whose matches count for a move made now."""
    return max(situation["week"]["starts_on"], situation["counts_from"])


def sure_text(facts):
    """One short sentence for the page about how much the number is worth."""
    games = facts["games"]
    if facts["points"] is None:
        return "No games stored yet."
    if games == 0:
        return "No games yet, so this is the average for the role."
    from_games = "1 game" if games == 1 else f"{games} games"
    if facts["sure"] == "good":
        return f"From the last {from_games}."
    return f"Only {from_games} so far, so this is a rough guess."


def games_left(mode, best_of, played=0):
    """How many games' worth of points a match still pays.

    With 'per_series' a 2-1 pays the same as a 2-0, so a best of 3 always pays for two games.
    """
    usual = scoring.WINS_NEEDED[best_of] if mode == "per_series" else USUAL_GAMES[best_of]
    return max(0, usual - played)


# ── The sums ─────────────────────────────────────────────────────────────────

def _per_game(form, item, chance):
    """Expected points in one game that his pro team wins with this chance."""
    if item[0] == "team":
        usual = form["usual"].get("Team")
    else:
        usual = form["usual"].get(form["roles"].get(item[1])) or form["usual"].get("anybody")
    if usual is None:
        return None
    games = form["games"].get(item, [])
    weight = len(games) + ROLE_GAMES
    points = (sum(game["points"] for game in games) + ROLE_GAMES * usual["points"]) / weight
    won = (sum(game["win"] for game in games) + ROLE_GAMES * usual["won"]) / weight
    # `points` already holds the wins he had. Only the difference with what we expect now is added.
    return points + (chance - won) * usual["win_is_worth"]


def _strength(form, team_id):
    """The share of games this pro team wins, held near a half while it has played little."""
    games = form["games"].get(("team", team_id), [])
    return (sum(game["win"] for game in games) + ROLE_GAMES / 2) / (len(games) + ROLE_GAMES)


def _chance(form, team_id, other_id):
    """The chance that the first team wins a game against the second. A half if they are equally strong."""
    ours, theirs = _strength(form, team_id), _strength(form, other_id)
    return ours / (ours + theirs)


def _usual_game(games):
    """The average game of a role, and how much more it pays when it is won."""
    won = [game["points"] for game in games if game["win"]]
    lost = [game["points"] for game in games if not game["win"]]
    return {
        "points": _mean(won + lost),
        "won": len(won) / len(games),
        "win_is_worth": _mean(won) - _mean(lost) if won and lost else 0,
    }


def _mean(numbers):
    return sum(numbers) / len(numbers)


def _sure(games):
    if games >= SURE_AFTER:
        return "good"
    return "rough" if games >= ROUGH_AFTER else "guess"


def _team_of(form, item):
    """The pro team behind an item, or None."""
    return item[1] if item[0] == "team" else form["teams"].get(item[1])


# ── Reading ──────────────────────────────────────────────────────────────────

def _read_form(league_id, day):
    """Everything the sums need, read once for the whole league:

    games   {item: [{"points": 21.5, "win": 1}, ...]}, the newest first
    roles   {player id: "Mid"}
    teams   {player id: pro team id}
    usual   {"Mid": what _usual_game() returns}, also "Team", and "anybody" for all players together
    """
    with db.reading():
        weights = rules.for_day(league_id, day)["scoring"]
        people = stored.people(league_id)
        player_games = stored.last_player_games(league_id, day, LAST_GAMES)
        team_games = stored.last_team_games(league_id, day, LAST_GAMES)

    games = defaultdict(list)
    for row in player_games:
        games["player", row["player_id"]].append(
            {"points": scoring.player_points(row, weights), "win": row["win"]})
    for team_id, rows in _group(team_games, "pro_team_id").items():
        games["team", team_id] = team_points_per_game(team_id, rows, weights)

    roles = {number: role for number, (role, _) in people.items()}
    by_role = defaultdict(list)
    for (kind, number), played in games.items():
        if kind == "team":
            by_role["Team"] += played
        else:
            by_role[roles[number]] += played
            by_role["anybody"] += played
    return {
        "games": games,
        "roles": roles,
        "teams": {number: team_id for number, (_, team_id) in people.items()},
        "usual": {role: _usual_game(played) for role, played in by_role.items()},
    }


def team_points_per_game(team_id, rows, weights):
    """A pro team also gets bonuses per match, such as a 2-0. They are spread over the games of that match."""
    found = []
    for games in _group(rows, "series_id").values():
        match = games[0]
        result = scoring.result_for(team_id, match) if match["state"] == "finished" else None
        bonus = scoring.pro_team_points(games, match["best_of"], weights, 0, result)     # 0 = no points per game
        for game in games:
            points = scoring.pro_team_points([{**game, "deaths": None}], 1, weights, 1, None)
            found.append({"points": round(points + bonus / len(games), 2), "win": game["win"]})
    return found


def _group(rows, column):
    """{value of the column: [rows]}, in the order they came."""
    groups = {}
    for row in rows:
        groups.setdefault(row[column], []).append(dict(row))
    return groups
