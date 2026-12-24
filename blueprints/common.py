"""Shared helpers used by multiple blueprints.

These used to live at module scope in app.py where any route could call them
directly. Post-split they sit in a package-local module imported by the
blueprints that need them (waivers, views).
"""

import clock
import database as db
from services import legacy_matchups as matchup_engine
from services import legacy_projections as projections


_DEFAULT_WEIGHTS = {"l3": 0.5, "avg": 0.3, "vs_opp": 0.2}


def _player_projection(player_name, pro_team, form, standings_map, cur_week_series, weights=None):
    """Return {ppg, ppw, ros, next_opp, vs_opp_avg} for a player.

    standings_map: {team_name: {wins, losses}} from db.get_pro_standings()
    cur_week_series: list of dicts with keys team_a, team_b, best_of, wins_a, wins_b
                     (in-progress or upcoming series for this week)
    """
    w = weights or _DEFAULT_WEIGHTS
    if not form or not pro_team:
        return {"ppg": 0.0, "ppw": 0.0, "ros": 0.0, "next_opp": None, "vs_opp_avg": None}

    form = dict(form) if not isinstance(form, dict) else form
    l3  = float(form.get("last_3_avg")  or 0)
    avg = float(form.get("season_avg")  or 0)

    upcoming_all = db.get_upcoming_matches_for_team(pro_team, limit=50)
    next_opp = None
    if upcoming_all:
        r = upcoming_all[0]
        next_opp = r["team_b"] if r["team_a"] == pro_team else r["team_a"]

    vs_opp_avg = db.get_player_vs_opponent_avg(player_name, next_opp) if next_opp else None

    if vs_opp_avg is not None:
        ppg = round(w["l3"] * l3 + w["avg"] * avg + w["vs_opp"] * vs_opp_avg, 2)
    else:
        total = w["l3"] + w["avg"]
        wl = w["l3"] / total if total else 0.6
        wa = w["avg"] / total if total else 0.4
        ppg = round(wl * l3 + wa * avg, 2)

    e_week = _expected_games_this_week(pro_team, standings_map, cur_week_series)
    e_ros  = _expected_games_remaining(pro_team, standings_map, upcoming_all)

    return {
        "ppg":        ppg,
        "ppw":        round(ppg * e_week, 1),
        "ros":        round(ppg * e_ros, 1),
        "next_opp":   next_opp,
        "vs_opp_avg": vs_opp_avg,
    }


def _team_projection(pro_team, standings_map, cur_week_series):
    """Projection for a fantasy Team slot (win×5 + baron×1 + dragon×1 per game avg)."""
    conn = db.get_db()
    row = conn.execute(
        """SELECT ROUND(AVG(
               CASE WHEN win THEN 5.0 ELSE 0 END
               + COALESCE(barons, 0) * 1.0
               + COALESCE(dragons, 0) * 1.0
           ), 2) AS avg_pts
           FROM game_results
           WHERE player_name = team_name AND team_name = ?""",
        (pro_team,),
    ).fetchone()
    conn.close()
    avg_pts = float(row["avg_pts"] or 0) if row else 0.0

    upcoming_all = db.get_upcoming_matches_for_team(pro_team, limit=50)
    next_opp = None
    if upcoming_all:
        r0 = upcoming_all[0]
        next_opp = r0["team_b"] if r0["team_a"] == pro_team else r0["team_a"]

    e_week = _expected_games_this_week(pro_team, standings_map, cur_week_series)
    e_ros  = _expected_games_remaining(pro_team, standings_map, upcoming_all)

    return {
        "ppg":        avg_pts,
        "ppw":        round(avg_pts * e_week, 1),
        "ros":        round(avg_pts * e_ros, 1),
        "next_opp":   next_opp,
        "vs_opp_avg": None,
    }


def _current_week_number():
    """Return the matchup week_number whose date range contains today, or None."""
    today = str(clock.today_utc())
    for wn in db.get_distinct_schedule_weeks():
        w_start, w_end = matchup_engine.week_date_range(wn)
        if w_start <= today <= w_end:
            return wn
    return None


def _expected_games(team_a, team_b, best_of, wins_a, wins_b, standings_map, pro_team):
    """Expected remaining games in a series, weighted by win probability."""
    st_a = standings_map.get(team_a, {})
    st_b = standings_map.get(team_b, {})
    ma = (st_a.get("wins") or 0) + (st_a.get("losses") or 0)
    mb = (st_b.get("wins") or 0) + (st_b.get("losses") or 0)
    p = projections.team_win_probability(
        st_a.get("wins") or 0, ma, st_b.get("wins") or 0, mb
    )
    if team_b == pro_team:
        p = 1.0 - p
    return projections.expected_games_remaining(best_of or 3, wins_a, wins_b, p)


def _expected_games_this_week(pro_team, standings_map, cur_week_series):
    return sum(
        _expected_games(s["team_a"], s["team_b"], s.get("best_of", 3),
                        s.get("wins_a", 0), s.get("wins_b", 0),
                        standings_map, pro_team)
        for s in cur_week_series
        if pro_team in (s["team_a"], s["team_b"])
    )


def _expected_games_remaining(pro_team, standings_map, upcoming_all):
    return sum(
        _expected_games(r["team_a"], r["team_b"], r.get("best_of") or 3,
                        0, 0, standings_map, pro_team)
        for r in upcoming_all
    )
