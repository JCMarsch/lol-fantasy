"""
Fantasy point scoring rules.
Adjust the weights below to tune your league's system.
"""

# Per-player scoring
PLAYER_WEIGHTS = {
    "kill":      3.0,
    "death":    -1.0,
    "assist":    1.5,
    "cs_per_10": 0.5,   # points per 10 CS
    "win_bonus": 2.0,
}

# Team slot scoring (pro team pick)
TEAM_WEIGHTS = {
    "win_bonus":     5.0,
    "baron":         1.0,
    "dragon":        1.0,
    "clean_sweep":   3.0,   # team wins series 3-0
    "perfect_game":  5.0,   # team ends a game with 0 total deaths
}


# ── Weight override ───────────────────────────────────────────────────────────

def apply_weights(settings: dict):
    """
    Update module-level weight dicts in-place from a league_settings dict.
    Call at startup and after any settings save so all callers see new values.
    """
    _pw_map = {
        "kill_pts": "kill", "death_pts": "death", "assist_pts": "assist",
        "cs_per_10_pts": "cs_per_10", "win_bonus_pts": "win_bonus",
    }
    _tw_map = {
        "team_win_pts": "win_bonus", "baron_pts": "baron", "dragon_pts": "dragon",
        "clean_sweep_pts": "clean_sweep", "perfect_game_pts": "perfect_game",
    }
    for db_key, wk in _pw_map.items():
        if db_key in settings:
            try:
                PLAYER_WEIGHTS[wk] = float(settings[db_key])
            except (ValueError, TypeError):
                pass
    for db_key, wk in _tw_map.items():
        if db_key in settings:
            try:
                TEAM_WEIGHTS[wk] = float(settings[db_key])
            except (ValueError, TypeError):
                pass


# ── Per-game calculators ───────────────────────────────────────────────────────

def calc_player_points(kills, deaths, assists, cs, win):
    pts = 0.0
    pts += kills   * PLAYER_WEIGHTS["kill"]
    pts += deaths  * PLAYER_WEIGHTS["death"]
    pts += assists * PLAYER_WEIGHTS["assist"]
    pts += (cs / 10) * PLAYER_WEIGHTS["cs_per_10"]
    if win:
        pts += PLAYER_WEIGHTS["win_bonus"]
    return round(pts, 2)


def calc_team_points(wins, barons, dragons, clean_sweep=False, perfect_game=False):
    pts = 0.0
    pts += wins   * TEAM_WEIGHTS["win_bonus"]
    pts += barons * TEAM_WEIGHTS["baron"]
    pts += dragons * TEAM_WEIGHTS["dragon"]
    if clean_sweep:
        pts += TEAM_WEIGHTS["clean_sweep"]
    if perfect_game:
        pts += TEAM_WEIGHTS["perfect_game"]
    return round(pts, 2)


# ── Bonus detection ────────────────────────────────────────────────────────────

def _detect_clean_sweeps(results):
    """
    Returns a set of team names that swept a series 3-0 on this date.

    Logic: group team rows (player_name == team_name) by team_name.
    If a team played exactly 3 games and won all 3, it's a sweep.
    Note: teams playing multiple series in one day may need manual review.
    """
    stats = {}
    for r in results:
        if r["player_name"] != r["team_name"]:
            continue  # player row, skip
        t = r["team_name"]
        if t not in stats:
            stats[t] = {"wins": 0, "total": 0}
        stats[t]["total"] += 1
        if r["win"]:
            stats[t]["wins"] += 1

    return {t for t, s in stats.items() if s["total"] == 3 and s["wins"] == 3}


def _detect_perfect_games(results):
    """
    Returns a set of team names that had at least one game where their
    total deaths across all 5 players was 0.

    Groups player rows by (team_name, base_game_id) and sums deaths.
    base_game_id strips the _{player_name} suffix added by fetcher.py.
    """
    game_deaths = {}  # (team_name, base_game_id) -> total deaths

    for r in results:
        if r["player_name"] == r["team_name"]:
            continue  # team row, skip
        gid = r["game_id"] or ""
        pname = r["player_name"]
        # Strip the _{player_name} suffix fetcher.py appends
        suffix = f"_{pname}"
        base_gid = gid[: -len(suffix)] if gid.endswith(suffix) else gid
        key = (r["team_name"], base_gid)
        game_deaths[key] = game_deaths.get(key, 0) + r["deaths"]

    return {team for (team, _), deaths in game_deaths.items() if deaths == 0}


# ── Lookup dict builder ────────────────────────────────────────────────────────

def build_lookup_dicts(game_results_rows):
    """
    Converts a flat list of game_results rows for a given day into the two
    lookup dicts expected by score_fantasy_team().

    Row convention (set by fetcher.py):
      - Player row: player_name != team_name  →  contributes to by_player only
      - Team row:   player_name == team_name  →  contributes to by_team only
                    (one row per team per game; holds wins/barons/dragons)

    This prevents wins from being counted 6× per game (5 players + 1 team row).
    """
    by_player = {}
    by_team = {}

    for r in game_results_rows:
        pname = r["player_name"]
        tname = r["team_name"]

        if pname == tname:
            agg = by_team.setdefault(tname, {"wins": 0, "barons": 0, "dragons": 0})
            if r["win"]:
                agg["wins"] += 1
            agg["barons"] += r["barons"]
            agg["dragons"] += r["dragons"]
        else:
            by_player.setdefault(pname, []).append(r)

    return by_player, by_team


# ── Fantasy team scorer ────────────────────────────────────────────────────────

def score_fantasy_team(roster_rows, results_by_player, results_by_team,
                       sweep_teams=None, perfect_game_teams=None):
    """
    roster_rows        : list of sqlite3.Row from get_roster()
    results_by_player  : dict  player_name -> list of game_results rows for the day
    results_by_team    : dict  team_name   -> aggregated {wins, barons, dragons}
    sweep_teams        : set of team names that swept 3-0 today
    perfect_game_teams : set of team names with a 0-death game today

    Returns list of dicts: {slot, player_name, points}
    """
    sweep_teams        = sweep_teams or set()
    perfect_game_teams = perfect_game_teams or set()
    scored = []

    for row in roster_rows:
        slot        = row["slot"]
        player_name = row["player_name"]
        # team_pick holds the pro team name for Team slots (may not exist on old rows)
        try:
            team_pick = row["team_pick"]
        except IndexError:
            team_pick = None

        if slot == "Team":
            if not team_pick:
                scored.append({"slot": slot, "player_name": None, "points": 0.0})
                continue
            agg = results_by_team.get(team_pick, {"wins": 0, "barons": 0, "dragons": 0})
            pts = calc_team_points(
                agg["wins"], agg["barons"], agg["dragons"],
                clean_sweep=(team_pick in sweep_teams),
                perfect_game=(team_pick in perfect_game_teams),
            )
            scored.append({"slot": slot, "player_name": team_pick, "points": pts})
        else:
            if player_name is None:
                scored.append({"slot": slot, "player_name": None, "points": 0.0})
                continue
            games = results_by_player.get(player_name, [])
            pts = sum(
                calc_player_points(
                    g["kills"], g["deaths"], g["assists"], g["cs"], g["win"]
                )
                for g in games
            )
            scored.append({"slot": slot, "player_name": player_name, "points": pts})

    return scored


# ── Full pipeline ──────────────────────────────────────────────────────────────

def calculate_scores(date_str):
    """
    Delete any existing fantasy_scores for date_str, then recalculate from
    game_results. Skips silently if no results exist for that date.
    Returns number of score entries written.
    """
    import database as db

    results = db.get_results_for_date(date_str)
    if not results:
        return 0

    # Delete existing scores for this date so corrections are reflected cleanly
    conn = db.get_db()
    conn.execute("DELETE FROM fantasy_scores WHERE date = ?", (date_str,))
    conn.commit()
    conn.close()

    by_player, by_team   = build_lookup_dicts(results)
    sweep_teams          = _detect_clean_sweeps(results)
    perfect_game_teams   = _detect_perfect_games(results)
    fantasy_teams        = db.get_all_fantasy_teams()
    total = 0

    for ft in fantasy_teams:
        roster = db.get_roster(ft["id"])
        scored = score_fantasy_team(
            roster, by_player, by_team, sweep_teams, perfect_game_teams
        )
        for entry in scored:
            db.upsert_fantasy_score(
                date=date_str,
                fantasy_team_id=ft["id"],
                player_name=entry["player_name"] or "",
                slot=entry["slot"],
                points=entry["points"],
            )
            total += 1

    # Roll up into weekly totals
    try:
        from datetime import date as _date
        from services import matchups as _matchups
        d = _date.fromisoformat(date_str)
        week_num = d.isocalendar()[1]
        _matchups.update_week_scores(week_num)
    except Exception:
        pass  # never let this break scoring

    return total


# ── Player form ────────────────────────────────────────────────────────────────

def calculate_form():
    """
    Compute form indicators for every player and upsert into player_form.
    Called daily after scoring.
    """
    import database as db
    from datetime import datetime, timezone

    players  = db.get_all_players()
    now_str  = datetime.now(timezone.utc).isoformat()

    for player in players:
        name = player["player_name"]
        log  = db.get_player_game_log(name)  # newest first

        if not log:
            db.upsert_player_form(name, 0.0, 0.0, "neutral", now_str)
            continue

        per_game = [
            calc_player_points(g["kills"], g["deaths"], g["assists"], g["cs"], g["win"])
            for g in log
        ]

        total_games = len(per_game)
        season_avg  = round(sum(per_game) / total_games, 2)
        last_3      = per_game[:3]
        last_3_avg  = round(sum(last_3) / len(last_3), 2)

        wins_pts   = [pts for pts, g in zip(per_game, log) if g["win"]]
        losses_pts = [pts for pts, g in zip(per_game, log) if not g["win"]]
        # Fall back to season_avg when a player has no wins/losses yet so the
        # projection's blend still produces a sensible number on day 1.
        avg_ppg_wins   = round(sum(wins_pts)   / len(wins_pts),   2) if wins_pts   else season_avg
        avg_ppg_losses = round(sum(losses_pts) / len(losses_pts), 2) if losses_pts else season_avg

        if season_avg > 0 and last_3_avg > season_avg * 1.15:
            indicator = "up"
        elif season_avg > 0 and last_3_avg < season_avg * 0.85:
            indicator = "down"
        else:
            indicator = "neutral"

        db.upsert_player_form(
            name, season_avg, last_3_avg, indicator, now_str,
            avg_ppg_wins, avg_ppg_losses,
        )
