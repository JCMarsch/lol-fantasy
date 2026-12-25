"""Fantasy points for one league and one day. Pure sums at the top, the database at the bottom.

A blank statistic (None) means the source has not given it. It scores nothing and the score is
marked partial. It is never treated as 0, because 0 deaths earns a bonus.
"""

from database import connection as db
from services import matchups, rosters, rules

# Games to win a best of N.
WINS_NEEDED = {1: 1, 2: 2, 3: 2, 5: 3, 7: 4}

PLAYER_STATS = ("kills", "deaths", "assists", "cs")
TEAM_STATS = ("deaths", "barons", "dragons")


# ── The sums ─────────────────────────────────────────────────────────────────

def player_points(game, weights):
    """One player in one game."""
    points = (game["kills"] or 0) * weights["kill"]
    points += (game["deaths"] or 0) * weights["death"]
    points += (game["assists"] or 0) * weights["assist"]
    points += (game["cs"] or 0) / 10 * weights["cs_per_10"]
    if game["win"]:
        points += weights["win"]
    return round(points, 2)


def pro_team_points(games, best_of, weights, share, result):
    """One pro team in one series.

    `share` evens out long series (see share_of) and applies to the per-game points only.
    `result` = (won, lost) from the fixture list, or None while the series is being played. It is
    not counted from the games, because a lost game that has not arrived would look like a sweep.
    """
    points = 0
    for game in games:
        points += game["win"] * weights["pro_win"]
        points += (game["barons"] or 0) * weights["baron"]
        points += (game["dragons"] or 0) * weights["dragon"]
    points *= share
    if best_of == 3 and result == (2, 0):
        points += weights["sweep_bo3"]
    if best_of == 5 and result == (3, 0):
        points += weights["sweep_bo5"]
    if any(game["deaths"] == 0 for game in games):       # None (blank) is not 0
        points += weights["deathless_game"]
    return points


def share_of(mode, best_of, games_played):
    """How much each game counts.

    per_series: a 2-1 pays like a 2-0, because each of its three games counts for two thirds.
    Never above 1, so a series that is still being played is not blown up.
    """
    if mode == "per_series":
        return min(1, WINS_NEEDED[best_of] / games_played)
    return 1


# ── One league, one day ──────────────────────────────────────────────────────

def score_day(league_id, day):
    """Delete and rewrite this league's scores for one day. Returns how many rows were written.

    It uses the roster and the rules of that day, so scoring an old day again is always safe.
    """
    with db.transaction():
        db.query("DELETE FROM scores WHERE league_id = ? AND match_date = ?", (league_id, day))
        in_season = db.one("SELECT 1 FROM fantasy_weeks WHERE league_id = ? AND ? BETWEEN starts_on AND ends_on",
                           (league_id, day))
        if not in_season:
            return 0
        day_rules = rules.for_day(league_id, day)
        written = 0
        for spot in rosters.on_day(league_id, day):
            score = _score_spot(league_id, day, spot, day_rules)
            if score:
                db.query("""INSERT INTO scores (league_id, match_date, fantasy_team_id, slot, player_id,
                                                pro_team_id, games, points, is_partial)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (league_id, day, spot["fantasy_team_id"], spot["slot"], spot["player_id"],
                          spot["pro_team_id"], score["games"], score["points"], int(score["is_partial"])))
                written += 1
        return written


def _score_spot(league_id, day, spot, day_rules):
    """Points of one roster spot, or None if he did not play that day."""
    is_team = spot["pro_team_id"] is not None
    lines = _team_lines(league_id, day, spot["pro_team_id"]) if is_team \
        else _player_lines(league_id, day, spot["player_id"])
    if not lines:
        return None

    stats = TEAM_STATS if is_team else PLAYER_STATS
    is_partial = any(line[stat] is None for line in lines for stat in stats)
    points = 0
    for games in _by_series(lines):
        series = games[0]                                # every line carries the facts of its series
        is_finished = series["state"] == "finished"
        total = series["stored"]
        if is_finished:
            total = max(series["wins_a"] + series["wins_b"], series["stored"])
        if series["stored"] < total:                     # a whole game has not arrived
            is_partial = True
        share = share_of(day_rules["season"]["series"], series["best_of"], total)
        if is_team:
            result = _result_for(spot["pro_team_id"], series) if is_finished else None
            points += pro_team_points(games, series["best_of"], day_rules["scoring"], share, result)
        else:
            points += share * sum(player_points(game, day_rules["scoring"]) for game in games)
    return {"games": len(lines), "points": round(points, 2), "is_partial": is_partial}


def _by_series(lines):
    """[[games of series 1], [games of series 2], ...]"""
    groups = {}
    for line in lines:
        groups.setdefault(line["series_id"], []).append(line)
    return groups.values()


def _result_for(pro_team_id, series):
    """(won, lost) as this pro team sees it."""
    if series["team_a_id"] == pro_team_id:
        return series["wins_a"], series["wins_b"]
    return series["wins_b"], series["wins_a"]


# Only games of competitions that this league covers, and none of a series that was cancelled: it counts for
# nobody, even if part of it was played. `stored` = games of the series that have arrived.
def _player_lines(league_id, day, player_id):
    return db.query("""
        SELECT x.*, s.id AS series_id, s.best_of, s.state, s.team_a_id, s.wins_a, s.wins_b,
               (SELECT COUNT(*) FROM pro_games other WHERE other.series_id = s.id) AS stored
        FROM player_games x
        JOIN pro_games g ON g.id = x.game_id
        JOIN pro_series s ON s.id = g.series_id
        JOIN league_competitions lc ON lc.competition_id = s.competition_id AND lc.league_id = ?
        WHERE x.player_id = ? AND s.match_date = ? AND s.state <> 'cancelled'
        ORDER BY s.id, g.game_no""", (league_id, player_id, day))


def _team_lines(league_id, day, pro_team_id):
    return db.query("""
        SELECT x.*, s.id AS series_id, s.best_of, s.state, s.team_a_id, s.wins_a, s.wins_b,
               (SELECT COUNT(*) FROM pro_games other WHERE other.series_id = s.id) AS stored
        FROM team_games x
        JOIN pro_games g ON g.id = x.game_id
        JOIN pro_series s ON s.id = g.series_id
        JOIN league_competitions lc ON lc.competition_id = s.competition_id AND lc.league_id = ?
        WHERE x.pro_team_id = ? AND s.match_date = ? AND s.state <> 'cancelled'
        ORDER BY s.id, g.game_no""", (league_id, pro_team_id, day))


# ── Work that waits ──────────────────────────────────────────────────────────

def queue_day(competition_id, day, now):
    """Called by the import, in the same transaction as the new games: every running league that
    covers this competition and this day has to be scored again."""
    db.query("""
        INSERT INTO scores_due (league_id, match_date, added_at)
        SELECT l.id, ?, ?
        FROM leagues l
        JOIN league_competitions lc ON lc.league_id = l.id
        JOIN fantasy_weeks w ON w.league_id = l.id AND ? BETWEEN w.starts_on AND w.ends_on
        WHERE lc.competition_id = ? AND l.status = 'active'
        ON CONFLICT DO NOTHING  -- all leagues""", (day, now, day, competition_id))


def score_waiting_days():
    """Score every waiting day of every league.

    A day stops waiting only when it has been scored. If one league fails, the error is written on
    its own row, it is tried again next time, and the other leagues are not held up.
    """
    for row in db.query("SELECT * FROM scores_due ORDER BY league_id, match_date  -- all leagues"):
        league_id, day = row["league_id"], row["match_date"]
        try:
            with db.transaction():
                score_day(league_id, day)
                matchups.write_results(league_id, day)   # a late correction also updates a closed week
                db.query("DELETE FROM scores_due WHERE league_id = ? AND match_date = ?", (league_id, day))
        except Exception as error:
            db.query("UPDATE scores_due SET last_error = ? WHERE league_id = ? AND match_date = ?",
                     (repr(error), league_id, day))
