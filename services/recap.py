"""Season recap computations.

Three pure(-ish) functions that each return a dict ready to splat into
recap.html's render_template context:

  compute_team_awards()    — champion, most consistent, best trade, waiver wire king
  compute_player_awards()  — best single game, highest overall, most improved, most consistent
  compute_fun_stats()      — closest matchup, biggest blowout, highest/lowest week

Called by the /recap route in app.py. No DB mutations.
"""

import math

import database as db
from services.legacy_scoring import calc_player_points


def _stdev(values):
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    return math.sqrt(sum((x - mean) ** 2 for x in values) / len(values))


def _points_after_trade(pid, team_id, resolve_date):
    """Sum a traded player's fantasy_scores for team_id from resolve_date onwards."""
    player = db.get_player_by_id(pid)
    if not player:
        return 0.0
    conn = db.get_db()
    row = conn.execute(
        """
        SELECT ROUND(COALESCE(SUM(points),0),2) AS total FROM fantasy_scores
        WHERE player_name = ? AND fantasy_team_id = ? AND date > ?
        """,
        (player["player_name"], team_id, resolve_date),
    ).fetchone()
    conn.close()
    return row["total"] if row else 0.0


def compute_team_awards():
    conn = db.get_db()
    champ_row = conn.execute(
        """
        SELECT ft.team_name, ROUND(SUM(fs.points),2) AS total
        FROM fantasy_scores fs JOIN fantasy_teams ft ON fs.fantasy_team_id = ft.id
        GROUP BY fs.fantasy_team_id ORDER BY total DESC LIMIT 1
        """
    ).fetchone()
    week_rows = conn.execute(
        "SELECT fantasy_team_id, total_points FROM week_scores"
    ).fetchall()
    conn.close()

    team_weekly = {}
    for r in week_rows:
        team_weekly.setdefault(r["fantasy_team_id"], []).append(r["total_points"])
    consistent = min(
        [(tid, _stdev(pts)) for tid, pts in team_weekly.items() if len(pts) >= 2],
        key=lambda x: x[1], default=None,
    )
    consistent_team_name = consistent_stdev = None
    if consistent:
        t = db.get_fantasy_team(consistent[0])
        consistent_team_name = t["team_name"]
        consistent_stdev     = round(consistent[1], 2)

    # Best trade: net points gained for each team since their trades resolved.
    conn = db.get_db()
    completed_trades = conn.execute(
        "SELECT * FROM trades WHERE status = 'completed'"
    ).fetchall()
    conn.close()

    trade_gains = {}
    for trade in completed_trades:
        players_in_trade = db.get_trade_players(trade["id"])
        resolve_date     = (trade["resolved_at"] or "")[:10]
        for p in players_in_trade:
            if not p["player_id"]:
                continue  # skip team-pick rows — no per-player scoring
            offering = trade["offering_team_id"]
            receiving = trade["receiving_team_id"]
            if p["direction"] == "offered":
                gain_team, loss_team = receiving, offering
            else:
                gain_team, loss_team = offering, receiving
            gain = _points_after_trade(p["player_id"], gain_team, resolve_date)
            loss = _points_after_trade(p["player_id"], loss_team, resolve_date)
            trade_gains[gain_team] = trade_gains.get(gain_team, 0) + gain
            trade_gains[loss_team] = trade_gains.get(loss_team, 0) - loss

    best_trade_team = best_trade_gain = None
    if trade_gains:
        best_tid = max(trade_gains, key=trade_gains.get)
        best_trade_team = db.get_fantasy_team(best_tid)["team_name"]
        best_trade_gain = round(trade_gains[best_tid], 2)

    # Waiver Wire King: total points from players acquired on successful claims.
    conn = db.get_db()
    successful_claims = conn.execute(
        "SELECT * FROM waiver_claims WHERE status = 'successful'"
    ).fetchall()
    conn.close()

    waiver_gains = {}
    for claim in successful_claims:
        player = db.get_player_by_id(claim["player_id"])
        if not player:
            continue
        claim_date = (claim["submitted_at"] or "")[:10]
        conn = db.get_db()
        row = conn.execute(
            """
            SELECT ROUND(COALESCE(SUM(points),0),2) AS total FROM fantasy_scores
            WHERE player_name = ? AND fantasy_team_id = ? AND date > ?
            """,
            (player["player_name"], claim["claiming_team_id"], claim_date),
        ).fetchone()
        conn.close()
        pts = row["total"] if row else 0.0
        waiver_gains[claim["claiming_team_id"]] = waiver_gains.get(claim["claiming_team_id"], 0) + pts

    waiver_king_name = waiver_king_pts = None
    if waiver_gains:
        wk_tid = max(waiver_gains, key=waiver_gains.get)
        waiver_king_name = db.get_fantasy_team(wk_tid)["team_name"]
        waiver_king_pts  = round(waiver_gains[wk_tid], 2)

    return {
        "champ_row": champ_row,
        "consistent_team_name": consistent_team_name,
        "consistent_stdev": consistent_stdev,
        "best_trade_team": best_trade_team,
        "best_trade_gain": best_trade_gain,
        "waiver_king_name": waiver_king_name,
        "waiver_king_pts": waiver_king_pts,
    }


def compute_player_awards():
    conn = db.get_db()
    game_rows = conn.execute(
        """
        SELECT player_name, date, kills, deaths, assists, cs, win FROM game_results
        WHERE player_name != team_name ORDER BY rowid
        """
    ).fetchall()

    best_game_pts    = None
    best_game_player = None
    best_game_date   = None
    best_game_score  = -999
    for g in game_rows:
        pts = calc_player_points(g["kills"], g["deaths"], g["assists"], g["cs"], g["win"])
        if pts > best_game_score:
            best_game_score  = pts
            best_game_pts    = pts
            best_game_player = g["player_name"]
            best_game_date   = g["date"]

    top_player_row = conn.execute(
        """
        SELECT player_name, ROUND(SUM(points),2) AS total
        FROM fantasy_scores WHERE player_name != ''
        GROUP BY player_name ORDER BY total DESC LIMIT 1
        """
    ).fetchone()
    conn.close()

    highest_overall_player = top_player_row["player_name"] if top_player_row else None
    highest_overall_pts    = top_player_row["total"]       if top_player_row else None

    # Most improved: avg points per game in second half minus first half.
    all_dates = sorted({g["date"] for g in game_rows})
    mid_date  = all_dates[len(all_dates) // 2] if all_dates else None
    most_improved_player = most_improved_delta = None
    if mid_date:
        player_halves = {}
        for g in game_rows:
            pts = calc_player_points(g["kills"], g["deaths"], g["assists"], g["cs"], g["win"])
            halves = player_halves.setdefault(g["player_name"], {"first": [], "second": []})
            half = "first" if g["date"] <= mid_date else "second"
            halves[half].append(pts)
        best_delta = -999
        for pname, halves in player_halves.items():
            if len(halves["first"]) >= 3 and len(halves["second"]) >= 3:
                delta = (sum(halves["second"]) / len(halves["second"])) - \
                        (sum(halves["first"])  / len(halves["first"]))
                if delta > best_delta:
                    best_delta = delta
                    most_improved_player = pname
                    most_improved_delta  = round(delta, 2)

    # Most consistent player: lowest stdev of per-game points (≥5 games).
    per_player_games = {}
    for g in game_rows:
        pts = calc_player_points(g["kills"], g["deaths"], g["assists"], g["cs"], g["win"])
        per_player_games.setdefault(g["player_name"], []).append(pts)
    consistent_player_name = consistent_player_sd = None
    eligible = [(p, _stdev(pts)) for p, pts in per_player_games.items() if len(pts) >= 5]
    if eligible:
        cp, csd = min(eligible, key=lambda x: x[1])
        consistent_player_name = cp
        consistent_player_sd   = round(csd, 2)

    return {
        "best_game_player": best_game_player,
        "best_game_pts": best_game_pts,
        "best_game_date": best_game_date,
        "highest_overall_player": highest_overall_player,
        "highest_overall_pts": highest_overall_pts,
        "most_improved_player": most_improved_player,
        "most_improved_delta": most_improved_delta,
        "consistent_player_name": consistent_player_name,
        "consistent_player_sd": consistent_player_sd,
    }


def compute_fun_stats():
    conn = db.get_db()
    matchup_rows = conn.execute(
        "SELECT * FROM matchups WHERE status = 'completed'"
    ).fetchall()
    ws_rows = conn.execute(
        "SELECT ws.*, ft.team_name FROM week_scores ws "
        "JOIN fantasy_teams ft ON ws.fantasy_team_id = ft.id"
    ).fetchall()
    conn.close()

    closest_matchup = biggest_blowout = None
    if matchup_rows:
        def _margin(m):
            return abs((m["home_points"] or 0) - (m["away_points"] or 0))
        closest_matchup = db.get_matchup_by_id(min(matchup_rows, key=_margin)["id"])
        biggest_blowout = db.get_matchup_by_id(max(matchup_rows, key=_margin)["id"])

    highest_week = max(ws_rows, key=lambda r: r["total_points"]) if ws_rows else None
    lowest_week  = min(ws_rows, key=lambda r: r["total_points"]) if ws_rows else None

    return {
        "closest_matchup": closest_matchup,
        "biggest_blowout": biggest_blowout,
        "highest_week": highest_week,
        "lowest_week": lowest_week,
    }
