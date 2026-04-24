"""Post-matchup debrief builder.

Given a completed matchup row and the per-slot score rows for both teams,
build a dict summarising the result for the /matchup/<id> template:
winner/margin/narrative, MVP, over- and under-performers, acquisition
breakdown, slot-by-slot comparison, consistency metrics, league-wide rank,
schedule-luck record, and weekly trend.

Callers: matchup_detail route in app.py. Pure read-only — no DB mutations.
"""

import database as db


def build_debrief(matchup, home_scores, away_scores, all_form, week_num,
                  games_this_week=None, week_start=None, week_end=None):
    """Return the debrief dict for a completed matchup, or None if not finished."""
    if matchup["status"] != "completed":
        return None

    home_pts = float(matchup["home_points"] or 0)
    away_pts = float(matchup["away_points"] or 0)
    winner_id = matchup["winner_team_id"]
    home_id   = matchup["home_team_id"]

    if winner_id == home_id:
        winner_name, loser_name = matchup["home_team_name"], matchup["away_team_name"]
        winner_pts, loser_pts   = home_pts, away_pts
        winner_rows, loser_rows = home_scores, away_scores
    elif winner_id:
        winner_name, loser_name = matchup["away_team_name"], matchup["home_team_name"]
        winner_pts, loser_pts   = away_pts, home_pts
        winner_rows, loser_rows = away_scores, home_scores
    else:
        winner_name = loser_name = None
        winner_pts, loser_pts   = home_pts, away_pts
        winner_rows, loser_rows = home_scores, away_scores

    margin = round(winner_pts - loser_pts, 1)

    gtw = games_this_week or {}

    all_player_names = [
        r["player_name"] for r in list(home_scores) + list(away_scores)
        if r["player_name"] and r["slot"] != "Team"
    ]
    all_team_names = [
        r["player_name"] for r in list(home_scores) + list(away_scores)
        if r["player_name"] and r["slot"] == "Team"
    ]
    week_game_stats = (
        db.get_player_week_stats(all_player_names, week_start, week_end)
        if week_start and week_end else {}
    )
    season_stat_avgs = db.get_player_season_stat_avgs(all_player_names)
    week_team_stats = (
        db.get_team_week_stats(all_team_names, week_start, week_end)
        if week_start and week_end else {}
    )
    per_game_players, per_game_teams = (
        db.get_player_week_stats_per_game(all_player_names, all_team_names, week_start, week_end)
        if week_start and week_end else ({}, {})
    )

    winner_enriched = _enrich_roster(
        winner_rows, winner_name, all_form, gtw,
        week_game_stats, season_stat_avgs, week_team_stats,
        per_game_players, per_game_teams,
    )
    loser_enriched = _enrich_roster(
        loser_rows, loser_name, all_form, gtw,
        week_game_stats, season_stat_avgs, week_team_stats,
        per_game_players, per_game_teams,
    )
    all_enriched = winner_enriched + loser_enriched

    scored = [p for p in all_enriched if p["pts"] > 0]
    mvp    = max(scored, key=lambda p: p["pts"]) if scored else None

    with_delta = [p for p in all_enriched if p["delta"] is not None]
    overperformer  = max(with_delta, key=lambda p:  p["delta"]) if with_delta else None
    underperformer = min(with_delta, key=lambda p:  p["delta"]) if with_delta else None

    winner_top = max(winner_enriched, key=lambda p: p["pts"]) if winner_enriched else None
    loser_top  = max(loser_enriched,  key=lambda p: p["pts"]) if loser_enriched  else None
    loser_worst = (min([p for p in loser_enriched if p["delta"] is not None],
                       key=lambda p: p["delta"])
                   if any(p["delta"] is not None for p in loser_enriched) else None)

    lines = _build_narrative(
        matchup, winner_name, loser_name, winner_pts, loser_pts,
        home_pts, away_pts, margin, winner_top, loser_worst, overperformer,
    )

    home_acq_totals, home_acq_counts = _acq_breakdown(
        winner_enriched if winner_id == home_id else loser_enriched, matchup["home_team_id"])
    away_acq_totals, away_acq_counts = _acq_breakdown(
        winner_enriched if winner_id != home_id else loser_enriched, matchup["away_team_id"])

    slot_comparison = _slot_comparison(
        winner_enriched if winner_id == home_id else loser_enriched,
        winner_enriched if winner_id != home_id else loser_enriched,
    )

    winner_met, winner_total = _consistency_score(winner_enriched)
    loser_met,  loser_total  = _consistency_score(loser_enriched)

    home_games = sum(1 for p in (winner_enriched if winner_id == home_id else loser_enriched) if p["pts"] > 0)
    away_games = sum(1 for p in (winner_enriched if winner_id != home_id else loser_enriched) if p["pts"] > 0)

    all_scores, home_rank, away_rank = _league_context(matchup, week_num)
    home_luck_wins, away_luck_wins, num_other = _schedule_luck(matchup, all_scores)
    home_trend = _season_trend(matchup["home_team_id"])
    away_trend = _season_trend(matchup["away_team_id"])

    return {
        "narrative": " ".join(lines),
        "mvp": mvp,
        "overperformer": overperformer,
        "underperformer": underperformer,
        "winner_top": winner_top,
        "loser_top": loser_top,
        "loser_worst": loser_worst,
        "winner_enriched": winner_enriched,
        "loser_enriched": loser_enriched,
        "margin": margin,
        "winner_name": winner_name,
        "loser_name": loser_name,
        "home_acq_totals": home_acq_totals,
        "home_acq_counts": home_acq_counts,
        "away_acq_totals": away_acq_totals,
        "away_acq_counts": away_acq_counts,
        "slot_comparison": slot_comparison,
        "home_team_name": matchup["home_team_name"],
        "away_team_name": matchup["away_team_name"],
        "winner_met": winner_met, "winner_total": winner_total,
        "loser_met": loser_met,   "loser_total": loser_total,
        "home_games": home_games, "away_games": away_games,
        "all_scores": all_scores,
        "home_rank": home_rank, "away_rank": away_rank,
        "home_luck_wins": home_luck_wins, "away_luck_wins": away_luck_wins,
        "num_other": num_other,
        "home_trend": home_trend, "away_trend": away_trend,
    }


def _enrich_roster(rows, team_name, all_form, gtw, week_game_stats,
                   season_stat_avgs, week_team_stats, per_game_players, per_game_teams):
    """Attach season averages, per-week stats, and delta-vs-expected to roster rows."""
    enriched = []
    for r in rows:
        name     = r["player_name"]
        pts      = float(r["pts"] or 0)
        slot     = r["slot"]
        pro_team = r["pro_team"] if "pro_team" in r.keys() else None
        form     = all_form.get(name) if name else None
        avg      = float(form["season_avg"] or 0) if form else 0
        if avg > 0:
            lookup_team = name if slot == "Team" else (pro_team or "")
            games    = gtw.get(lookup_team, 1)
            expected = round(avg * games, 1)
            delta    = round(pts - expected, 1)
        else:
            expected = None
            delta    = None
        if slot == "Team":
            ts = week_team_stats.get(name, {})
            enriched.append({
                "player_name": name, "slot": slot, "pts": pts,
                "season_avg": avg, "expected": expected, "delta": delta,
                "team_name": team_name,
                "wins": ts.get("wins", 0), "barons": ts.get("barons", 0),
                "dragons": ts.get("dragons", 0), "games": ts.get("games", 0),
                "kills": 0, "assists": 0, "deaths": 0, "cs": 0,
                "kills_avg": None, "assists_avg": None,
                "deaths_avg": None, "cs_avg": None,
                "per_game": per_game_teams.get(name, []),
            })
        else:
            gs    = week_game_stats.get(name, {})
            sa    = season_stat_avgs.get(name, {})
            games = gs.get("games", 0)
            enriched.append({
                "player_name": name, "slot": slot, "pts": pts,
                "season_avg": avg, "expected": expected, "delta": delta,
                "team_name": team_name,
                "kills":   gs.get("kills",   0),
                "assists": gs.get("assists",  0),
                "deaths":  gs.get("deaths",   0),
                "cs":      gs.get("cs",       0),
                "games":   games,
                "kills_avg":   sa.get("kills_avg"),
                "assists_avg": sa.get("assists_avg"),
                "deaths_avg":  sa.get("deaths_avg"),
                "cs_avg":      sa.get("cs_avg"),
                "wins": None, "barons": None, "dragons": None,
                "per_game": per_game_players.get(name, []),
            })
    return enriched


def _build_narrative(matchup, winner_name, loser_name, winner_pts, loser_pts,
                     home_pts, away_pts, margin, winner_top, loser_worst, overperformer):
    lines = []
    if winner_name:
        lines.append(f"{winner_name} defeated {loser_name} {winner_pts:.1f}–{loser_pts:.1f} (margin: +{margin}).")
    else:
        lines.append(f"It finished a draw — {matchup['home_team_name']} {home_pts:.1f}–{away_pts:.1f} {matchup['away_team_name']}.")

    if winner_top and winner_top["pts"] > 0:
        delta_str = (f", {'+' if winner_top['delta'] >= 0 else ''}{winner_top['delta']:.1f} vs avg"
                     if winner_top["delta"] is not None else "")
        lines.append(f"{winner_name} were led by {winner_top['player_name']} ({winner_top['pts']:.1f} pts{delta_str}).")

    if loser_worst and loser_worst["delta"] is not None and loser_worst["delta"] < -3:
        lines.append(f"{loser_worst['player_name']} struggled for {loser_name}, putting up just "
                     f"{loser_worst['pts']:.1f} pts ({loser_worst['delta']:.1f} vs avg).")

    if overperformer and overperformer["delta"] is not None and overperformer["delta"] > 5:
        lines.append(f"Standout of the week: {overperformer['player_name']} "
                     f"({overperformer['pts']:.1f} pts, {'+' if overperformer['delta'] >= 0 else ''}"
                     f"{overperformer['delta']:.1f} above average).")

    if margin < 15 and winner_name:
        lines.append(f"It was a close one — just {margin} points separated the two sides.")
    elif margin > 60 and winner_name:
        lines.append(f"A dominant performance — {winner_name} won by a commanding {margin} points.")
    return lines


def _acq_breakdown(enriched, team_id):
    """Split points totals by how each roster member was acquired (draft/waiver/trade)."""
    acq = db.get_roster_acquisition_types(team_id)
    roster = db.get_roster(team_id)
    by_name_pid  = {r["player_name"]: r["player_id"] for r in roster if r["player_id"]}
    by_name_pick = {r["team_pick"]:   r["team_pick"] for r in roster if r["team_pick"]}

    totals = {"draft": 0.0, "waiver": 0.0, "trade": 0.0}
    counts = {"draft": 0, "waiver": 0, "trade": 0}
    for p in enriched:
        name = p["player_name"]
        if not name:
            continue
        pid  = by_name_pid.get(name)
        pick = by_name_pick.get(name)
        if pid:
            key = pid
        elif pick:
            key = ("team", pick)
        else:
            key = None
        atype = acq.get(key, "draft")
        totals[atype] = round(totals[atype] + p["pts"], 2)
        counts[atype] += 1
    return totals, counts


def _slot_comparison(home_enriched, away_enriched):
    """Per-slot home-vs-away winner breakdown for the matchup template."""
    slot_order = ["Top", "Jungle", "Mid", "ADC", "Support", "Flex", "Team"]
    home_by_slot = {p["slot"]: p["pts"] for p in home_enriched}
    away_by_slot = {p["slot"]: p["pts"] for p in away_enriched}
    out = []
    for slot in slot_order:
        hp = home_by_slot.get(slot)
        ap = away_by_slot.get(slot)
        if hp is None and ap is None:
            continue
        hp = hp or 0.0
        ap = ap or 0.0
        out.append({
            "slot": slot,
            "home_pts": hp,
            "away_pts": ap,
            "home_won": hp > ap,
            "away_won": ap > hp,
        })
    return out


def _consistency_score(enriched):
    """Return (players who met/beat season avg, total players with delta)."""
    met   = sum(1 for p in enriched if p["delta"] is not None and p["delta"] >= 0 and p["player_name"])
    total = sum(1 for p in enriched if p["delta"] is not None and p["player_name"])
    return met, total


def _league_context(matchup, week_num):
    """Return (all_scores_sorted, home_rank, away_rank) for the matchup's week."""
    all_teams    = db.get_all_fantasy_teams()
    week_scores  = db.get_week_scores(week_num)
    all_scores   = sorted(
        [{"team_id": t["id"], "team_name": t["team_name"],
          "pts": week_scores.get(t["id"], 0.0)} for t in all_teams],
        key=lambda x: -x["pts"]
    )
    home_rank = next((i+1 for i, s in enumerate(all_scores) if s["team_id"] == matchup["home_team_id"]), None)
    away_rank = next((i+1 for i, s in enumerate(all_scores) if s["team_id"] == matchup["away_team_id"]), None)
    return all_scores, home_rank, away_rank


def _schedule_luck(matchup, all_scores):
    """Count how many teams each side would have beaten this week."""
    home_pts = float(matchup["home_points"] or 0)
    away_pts = float(matchup["away_points"] or 0)
    home_luck = sum(1 for s in all_scores
                    if s["team_id"] != matchup["home_team_id"] and home_pts > s["pts"])
    away_luck = sum(1 for s in all_scores
                    if s["team_id"] != matchup["away_team_id"] and away_pts > s["pts"])
    return home_luck, away_luck, len(all_scores) - 1


def _season_trend(team_id):
    return [{"week": r["week_number"], "pts": float(r["total_points"])}
            for r in db.get_all_week_scores_for_team(team_id)]
