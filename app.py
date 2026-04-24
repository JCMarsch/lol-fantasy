from dotenv import load_dotenv
load_dotenv()

from flask import Flask, render_template, request, redirect, url_for, flash, session, send_file, abort
from datetime import date, timedelta, datetime, timezone
from werkzeug.security import generate_password_hash, check_password_hash
import os

import database as db
import fetcher
import scoring as scoring_module
import draft as draft_manager
import waivers as waiver_wire
import matchups as matchup_engine
import trades as trade_engine
import queued_moves as move_queue
import notifications as notif
import lolesports_schedule as lolesports_mod
import splits as split_detector
import projections
import debrief as debrief_mod
import recap as recap_mod
from scheduler import start_scheduler, recalculate_scores_for_date
from auth import login_required, admin_required, get_current_user, is_team_owner
from scoring import calc_player_points, calculate_form, calculate_scores
from helpers import SLOTS, _SLOT_RANK, _sort_roster, _champ_key, _week_range, is_roster_locked
from blueprints.account import account_bp
from blueprints.admin import admin_bp
from blueprints.auth import auth_bp
from blueprints.common import _player_projection, _team_projection, _current_week_number
from blueprints.draft import draft_bp
from blueprints.lck import lck_bp
from blueprints.trades import trades_bp
from blueprints.waivers import waivers_bp

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-me-before-sharing")
app.register_blueprint(auth_bp)
app.register_blueprint(account_bp)
app.register_blueprint(admin_bp)
app.register_blueprint(draft_bp)
app.register_blueprint(lck_bp)
app.register_blueprint(trades_bp)
app.register_blueprint(waivers_bp)

db.init_db()
# Apply any saved scoring weight overrides from DB
scoring_module.apply_weights(db.get_league_settings())
start_scheduler(app)


# ── Data Dragon champion icon helpers ────────────────────────────────────────
_DDRAGON_FALLBACK = "26.6.1"
_DDRAGON_VERSION: str | None = None


def _get_ddragon_version() -> str:
    """Return the current Data Dragon patch version, cached per process.

    Fetched lazily on first call so a fresh gunicorn worker isn't blocked on
    network during import; falls back to a known recent version on failure.
    """
    global _DDRAGON_VERSION
    if _DDRAGON_VERSION is not None:
        return _DDRAGON_VERSION
    try:
        import requests
        r = requests.get(
            "https://ddragon.leagueoflegends.com/api/versions.json", timeout=5
        )
        if r.ok:
            _DDRAGON_VERSION = r.json()[0]
            return _DDRAGON_VERSION
    except Exception:
        pass
    _DDRAGON_VERSION = _DDRAGON_FALLBACK
    return _DDRAGON_VERSION


@app.context_processor
def inject_globals():
    user  = get_current_user()
    count = 0
    if user and user["fantasy_team_id"]:
        count = db.get_unread_count(user["fantasy_team_id"])
    state = draft_manager.load_state()
    draft_complete = bool(state and state.get("complete"))
    team_logos = db.get_all_team_logos()
    league_settings = db.get_league_settings()
    return {
        "unread_notifications": count,
        "draft_complete": draft_complete,
        "team_logos": team_logos,
        "ddragon_version": _get_ddragon_version(),
        "league_settings": league_settings,
    }


# ── Pages ─────────────────────────────────────────────────────────────────────

@app.route("/")
@login_required
def standings():
    settings     = db.get_league_settings()
    season_start = settings.get("season_start_date") or None

    week_start, week_end = _week_range()
    rows = db.get_standings_with_weekly(week_start, week_end, season_start)
    ranked = matchup_engine.rank_standings(rows)
    standings_list = [(i + 1, row) for i, row in enumerate(ranked)]
    last_updated = db.get_last_updated()
    records = {row["id"]: db.get_team_record(row["id"]) for _, row in standings_list}

    # Week-over-week movement: compare current rank to rank at end of previous week
    today = date.today()
    prev_week_end = str(today - timedelta(days=today.weekday() + 1))  # last Sunday
    prev_rows  = db.get_standings_prev_week(prev_week_end, season_start)
    prev_ranked = matchup_engine.rank_standings(list(prev_rows))
    prev_ranks = {r["id"]: (i + 1) for i, r in enumerate(prev_ranked)}
    movement = {row["id"]: prev_ranks.get(row["id"], rank) - rank
                for rank, (_, row) in enumerate(standings_list, 1)}

    return render_template("standings.html", standings=standings_list,
                           last_updated=last_updated, records=records,
                           movement=movement)


@app.route("/my-team")
@login_required
def my_team():
    user = get_current_user()
    if not user or not user["fantasy_team_id"]:
        flash("You don't have a fantasy team assigned yet — ask the admin.")
        return redirect(url_for("standings"))
    team = db.get_fantasy_team(user["fantasy_team_id"])
    return redirect(url_for("team_detail", team_name=team["team_name"]))


@app.route("/players")
@login_required
def players():
    year         = request.args.get("year") or None
    role         = request.args.get("role") or None
    week_key     = request.args.get("week", "all")
    split_param  = request.args.get("split")
    week_options = db.get_weeks_with_data()
    split_options = split_detector.get_splits()

    # Week filter wins if set; otherwise fall back to split filter (defaults to current).
    filter_start = filter_end = None
    split_label = None
    selected_split_key = "all"

    if week_key != "all":
        for w in week_options:
            if f"{w['iso_year']}-{w['iso_week']}" == week_key:
                filter_start, filter_end = w["start_date"], w["end_date"]
                break
    elif year is None:
        # Only apply a split filter when no explicit year is chosen.
        active_split, selected_split_key = split_detector.resolve_split_filter(split_param)
        if active_split:
            filter_start = active_split["start_date"]
            filter_end   = active_split["end_date"]
            split_label  = active_split["name"]

    if filter_start and filter_end:
        all_players    = db.get_players_with_stats_for_range(filter_start, filter_end, role)
        _team_stats    = db.get_pro_team_stats_for_range(filter_start, filter_end)
    else:
        all_players = db.get_players_with_stats(year)
        if role:
            all_players = [p for p in all_players if p["role"] == role]
        _team_stats = db.get_pro_team_stats()

    # Pre-sort teams by approx_pts descending so the table default is highest pts first
    pro_team_stats = sorted(
        _team_stats.items(),
        key=lambda kv: kv[1]["approx_pts"] or 0,
        reverse=True,
    )

    years = db.get_game_result_years()

    # Build projections for all players
    week_start_p, week_end_p = _week_range()
    user = get_current_user()
    user_weights = {"l3": (user or {}).get("pred_weight_l3", 0.5),
                    "avg": (user or {}).get("pred_weight_avg", 0.3),
                    "vs_opp": (user or {}).get("pred_weight_vs_opp", 0.2)}
    try:
        lck_standings_p = db.get_pro_standings(lolesports_mod.LCK_LEAGUE_ID)
        standings_map_p = {r["team_name"]: {"wins": r["wins"] or 0, "losses": r["losses"] or 0}
                           for r in (lck_standings_p or [])}
        series_list_p, _ = lolesports_mod.get_series_states_for_week(week_start_p, week_end_p)
        cur_week_series_p = [dict(vars(s)) for s in series_list_p]
    except Exception:
        standings_map_p, cur_week_series_p = {}, []
    all_form_p = {name: dict(row) for name, row in db.get_all_player_form().items()}
    player_projections = {}
    for p in all_players:
        pname = p["player_name"]
        player_projections[pname] = _player_projection(
            pname, p["team_name"], all_form_p.get(pname),
            standings_map_p, cur_week_series_p, user_weights
        )

    return render_template("players.html", players=all_players,
                           years=years, selected_year=year, selected_role=role,
                           week_options=week_options, selected_week_key=week_key,
                           split_options=split_options, selected_split_key=selected_split_key,
                           split_label=split_label,
                           pro_team_stats=pro_team_stats,
                           player_projections=player_projections)


@app.route("/team/<team_name>")
@login_required
def team_detail(team_name):
    team = db.get_fantasy_team_by_name(team_name)
    if not team:
        flash(f"Team '{team_name}' not found.")
        return redirect(url_for("standings"))

    settings     = db.get_league_settings()
    season_start = settings.get("season_start_date") or None

    week_start, week_end = _week_range()
    standings = db.get_standings_with_weekly(week_start, week_end, season_start)
    team_stats = next((r for r in standings if r["id"] == team["id"]), None)
    total_points = team_stats["total_points"] if team_stats else 0
    week_points  = team_stats["week_points"]  if team_stats else 0

    roster = _sort_roster(db.get_roster(team["id"]))
    games_this_week = db.get_games_played_this_week(week_start, week_end)

    # Week filter
    week_options = db.get_weeks_with_data()
    selected_week_key = request.args.get("week", "all")
    filter_start = filter_end = None
    if selected_week_key != "all":
        for w in week_options:
            if f"{w['iso_year']}-{w['iso_week']}" == selected_week_key:
                filter_start, filter_end = w["start_date"], w["end_date"]
                break

    score_rows = db.get_team_scores_by_date(team["id"])

    # Apply week filter to score history
    if filter_start and filter_end:
        score_rows = [r for r in score_rows if filter_start <= r["date"] <= filter_end]

    # Group score rows by date
    from itertools import groupby
    score_dates = [
        (d, list(entries))
        for d, entries in groupby(score_rows, key=lambda r: r["date"])
    ]

    # Per-player points for the selected period
    player_totals = {}
    for r in score_rows:
        if r["player_name"]:
            player_totals[r["player_name"]] = round(
                player_totals.get(r["player_name"], 0) + r["points"], 2
            )

    all_form = db.get_all_player_form()
    player_game_stats = db.get_roster_player_stats(team["id"], filter_start, filter_end)
    team_tx_history   = db.get_transaction_history(team_id=team["id"], limit=30)

    other_teams = [t for t in db.get_all_fantasy_teams() if t["id"] != team["id"]]
    h2h_records = [
        {"opponent": t, "record": db.get_h2h_record(team["id"], t["id"])}
        for t in other_teams
    ]

    # Projections
    user = get_current_user()
    user_weights = {"l3": (user or {}).get("pred_weight_l3", 0.5),
                    "avg": (user or {}).get("pred_weight_avg", 0.3),
                    "vs_opp": (user or {}).get("pred_weight_vs_opp", 0.2)}
    try:
        lck_standings = db.get_pro_standings(lolesports_mod.LCK_LEAGUE_ID)
        standings_map = {r["team_name"]: {"wins": r["wins"] or 0, "losses": r["losses"] or 0}
                         for r in (lck_standings or [])}
        series_list, _ = lolesports_mod.get_series_states_for_week(week_start, week_end)
        cur_week_series = [dict(vars(s)) for s in series_list]
    except Exception:
        standings_map, cur_week_series = {}, []

    roster_projections = {}
    for r in roster:
        rd = dict(r)
        if r["slot"] == "Team":
            team_pick = rd.get("team_pick") or ""
            if team_pick:
                roster_projections[team_pick] = _team_projection(
                    team_pick, standings_map, cur_week_series
                )
        else:
            pname    = r["player_name"]
            pro_team = rd.get("pro_team") or rd.get("team_name") or ""
            if pname and pro_team:
                roster_projections[pname] = _player_projection(
                    pname, pro_team, all_form.get(pname), standings_map, cur_week_series, user_weights
                )

    score_rows_json = [dict(r) for r in score_rows]
    roster_proj_json = {}
    for r in roster:
        pick = r["team_pick"] if r["slot"] == "Team" else r["player_name"]
        if pick:
            proj = roster_projections.get(pick, {})
            roster_proj_json[pick] = {
                "slot": r["slot"],
                "ppw": proj.get("ppw", 0),
                "ros": proj.get("ros", 0),
            }

    return render_template(
        "team_detail.html",
        team=team,
        roster=roster,
        score_dates=score_dates,
        score_rows_json=score_rows_json,
        roster_proj_json=roster_proj_json,
        player_totals=player_totals,
        total_points=total_points,
        week_points=week_points,
        can_edit=is_team_owner(team["id"]),
        all_form=all_form,
        week_options=week_options,
        selected_week_key=selected_week_key,
        player_game_stats=player_game_stats,
        team_tx_history=team_tx_history,
        games_this_week=games_this_week,
        h2h_records=h2h_records,
        roster_projections=roster_projections,
    )


@app.route("/player/<player_name>")
@login_required
def player_detail(player_name):
    player = db.get_player_by_name(player_name)
    if not player:
        flash(f"Player '{player_name}' not found.")
        return redirect(url_for("players"))

    split_options = split_detector.get_splits()
    active_split, selected_split_key = split_detector.resolve_split_filter(
        request.args.get("split")
    )
    split_label = active_split["name"] if active_split else "All-time"

    if active_split:
        raw_log = db.get_player_game_log(
            player_name,
            start_date=active_split["start_date"],
            end_date=active_split["end_date"],
        )
    else:
        raw_log = db.get_player_game_log(player_name)

    game_log = []
    for g in raw_log:
        pts = calc_player_points(g["kills"], g["deaths"], g["assists"], g["cs"], g["win"])
        game_log.append({
            "date":               g["date"],
            "kills":              g["kills"],
            "deaths":             g["deaths"],
            "assists":            g["assists"],
            "cs":                 g["cs"],
            "win":                g["win"],
            "fantasy_points":     pts,
            "opponent_name":      g["opponent_name"] or "",
            "series_game_number": g["series_game_number"] or 1,
            "game_id":            g["game_id"] or "",
            "champion":           g["champion"] or "",
            "champion_key":       _champ_key(g["champion"] or ""),
        })

    # Compute running series score (e.g. "1–1") for each game.
    # Sort each series group by game_id (OE gameids are sequentially assigned,
    # so lexicographic sort = chronological order), then override
    # series_game_number with the position in that sorted list.
    series_groups: dict = {}
    for g in game_log:
        key = (g["date"], g["opponent_name"])
        series_groups.setdefault(key, []).append(g)

    for g in game_log:
        key = (g["date"], g["opponent_name"])
        group = sorted(series_groups[key], key=lambda x: x["game_id"])
        idx = next(i for i, x in enumerate(group) if x is g)
        g["series_game_number"] = idx + 1   # recompute from game_id order
        wins   = sum(1 for x in group[:idx + 1] if x["win"])
        losses = sum(1 for x in group[:idx + 1] if not x["win"])
        g["series_score"] = f"{wins}–{losses}"

    games = len(game_log)
    summary = {
        "games":       games,
        "avg_kills":   round(sum(g["kills"]   for g in game_log) / games, 1) if games else 0,
        "avg_deaths":  round(sum(g["deaths"]  for g in game_log) / games, 1) if games else 0,
        "avg_assists": round(sum(g["assists"] for g in game_log) / games, 1) if games else 0,
        "avg_cs":      round(sum(g["cs"]      for g in game_log) / games, 1) if games else 0,
        "total_points": round(sum(g["fantasy_points"] for g in game_log), 2),
        "pts_per_game": round(sum(g["fantasy_points"] for g in game_log) / games, 2) if games else 0,
    }

    # Lifetime form table only makes sense in the All-time view.
    form = db.get_player_form(player_name) if active_split is None else None

    # Projection
    user = get_current_user()
    user_weights = {"l3": (user or {}).get("pred_weight_l3", 0.5),
                    "avg": (user or {}).get("pred_weight_avg", 0.3),
                    "vs_opp": (user or {}).get("pred_weight_vs_opp", 0.2)}
    pro_team = player["team_name"] if player else None
    week_start, week_end = _week_range()
    try:
        lck_standings = db.get_pro_standings(lolesports_mod.LCK_LEAGUE_ID)
        standings_map = {r["team_name"]: {"wins": r["wins"] or 0, "losses": r["losses"] or 0}
                         for r in (lck_standings or [])}
        series_list, _ = lolesports_mod.get_series_states_for_week(week_start, week_end)
        cur_week_series = [dict(vars(s)) for s in series_list]
    except Exception:
        standings_map, cur_week_series = {}, []
    projection = _player_projection(
        player_name, pro_team, form, standings_map, cur_week_series, user_weights
    ) if pro_team else None

    return render_template("player_detail.html", player=player,
                           game_log=game_log, summary=summary, form=form,
                           split_options=split_options,
                           selected_split_key=selected_split_key,
                           split_label=split_label,
                           projection=projection,
                           user=user)


@app.route("/pro-team/<team_name>")
@login_required
def pro_team_detail(team_name):
    series = db.get_pro_team_series(team_name)
    logos  = db.get_all_team_logos()
    logo   = logos.get(team_name, "")
    return render_template("pro_team_detail.html",
                           team_name=team_name, series=series, logo=logo, team_logos=logos)


@app.route("/scores")
@login_required
def scores():
    selected_date = request.args.get("date", str(date.today()))
    score_rows = db.get_scores_for_date(selected_date)
    return render_template("scores.html", score_rows=score_rows,
                           selected_date=selected_date)


# ── Draft ─────────────────────────────────────────────────────────────────────







# ── Waivers ───────────────────────────────────────────────────────────────────

# ── Trades ────────────────────────────────────────────────────────────────────

# ── Notifications ──────────────────────────────────────────────────────────────




@app.route("/matchup/<int:matchup_id>")
@login_required
def matchup_detail(matchup_id):
    matchup = db.get_matchup_by_id(matchup_id)
    if not matchup:
        flash("Matchup not found.")
        return redirect(url_for("account.schedule"))

    week_num   = matchup["week_number"]
    year       = date.today().year
    week_start, week_end = matchup_engine.week_date_range(week_num, year)

    def team_week_scores(team_id):
        """Per-slot fantasy scores for a team within the matchup week, with pro_team."""
        conn = db.get_db()
        rows = conn.execute(
            """
            SELECT fs.slot, fs.player_name, ROUND(SUM(fs.points), 2) AS pts,
                   p.team_name AS pro_team, p.image_url AS image_url
            FROM fantasy_scores fs
            LEFT JOIN draft_picks dp ON dp.fantasy_team_id = fs.fantasy_team_id
                                    AND dp.slot = fs.slot
            LEFT JOIN players p ON dp.player_id = p.id
            WHERE fs.fantasy_team_id = ? AND fs.date BETWEEN ? AND ?
            GROUP BY fs.slot, fs.player_name
            ORDER BY fs.slot
            """,
            (team_id, week_start, week_end),
        ).fetchall()
        conn.close()
        return rows

    home_scores = _sort_roster(team_week_scores(matchup["home_team_id"]))
    away_scores = _sort_roster(team_week_scores(matchup["away_team_id"]))
    live_scores = db.get_week_scores(week_num)
    all_form    = db.get_all_player_form()
    games_this_week = db.get_games_played_this_week(week_start, week_end)

    series_states, proj_is_estimated = lolesports_mod.get_series_states_for_week(week_start, week_end)
    standings = db.get_pro_standings(lolesports_mod.LCK_LEAGUE_ID)
    team_records = {
        s["team_name"]: (int(s["wins"] or 0), int((s["wins"] or 0) + (s["losses"] or 0)))
        for s in standings
    }
    team_form = {
        name: projections.TeamForm(
            avg_ppg_wins=float(row["avg_ppg_wins"] or 0.0),
            avg_ppg_losses=float(row["avg_ppg_losses"] or 0.0),
        )
        for name, row in all_form.items()
    }
    projection = projections.project_matchup(
        home_rows=home_scores,
        away_rows=away_scores,
        series_states=series_states,
        team_form=team_form,
        team_records=team_records,
    )

    live_home = live_scores.get(matchup["home_team_id"], 0.0)
    live_away = live_scores.get(matchup["away_team_id"], 0.0)
    debrief = debrief_mod.build_debrief(matchup, home_scores, away_scores, all_form, week_num, games_this_week, week_start, week_end)

    return render_template(
        "matchup_detail.html",
        matchup=matchup,
        home_scores=home_scores,
        away_scores=away_scores,
        live_home=live_home,
        live_away=live_away,
        all_form=all_form,
        games_this_week=games_this_week,
        games_remaining=projection.per_team_expected_games,
        per_player_proj=projection.per_player_points,
        per_player_ppg=projection.per_player_ppg,
        proj_home_remaining=projection.home_total,
        proj_away_remaining=projection.away_total,
        proj_home_final=round(live_home + projection.home_total, 1),
        proj_away_final=round(live_away + projection.away_total, 1),
        proj_is_estimated=proj_is_estimated,
        debrief=debrief,
    )


@app.route("/current-matchup")
@login_required
def current_matchup():
    my_team_id = session.get("fantasy_team_id")
    if not my_team_id:
        flash("No fantasy team assigned.")
        return redirect(url_for("account.schedule"))
    week_num = _current_week_number()
    if week_num is None:
        flash("No active matchup week found.")
        return redirect(url_for("account.schedule"))
    matchups = db.get_matchups_for_week(week_num)
    for m in matchups:
        if m["home_team_id"] == my_team_id or m["away_team_id"] == my_team_id:
            return redirect(url_for("matchup_detail", matchup_id=m["id"]))
    flash("No matchup found for the current week.")
    return redirect(url_for("account.schedule"))


@app.route("/power-rankings")
@login_required
def power_rankings():
    weeks        = db.get_distinct_ranked_weeks()
    selected_week = request.args.get("week", weeks[0] if weeks else None)
    rankings     = []
    if selected_week:
        selected_week = int(selected_week)
        rankings = db.get_power_rankings(selected_week)
    return render_template("power_rankings.html", rankings=rankings,
                           weeks=weeks, selected_week=selected_week)


# ── Admin ─────────────────────────────────────────────────────────────────────





@app.route("/recap")
@login_required
def season_recap():
    ctx = {}
    ctx.update(recap_mod.compute_team_awards())
    ctx.update(recap_mod.compute_player_awards())
    ctx.update(recap_mod.compute_fun_stats())
    return render_template("recap.html", **ctx)





@app.route("/playoffs")
@login_required
def playoffs():
    settings = db.get_league_settings()
    if settings.get("playoffs_enabled") != "1":
        flash("Playoffs have not been enabled yet.")
        return redirect(url_for("standings"))
    matchups = db.get_playoff_matchups()
    # Group by bracket → round → list of matchups
    bracket_data = {"upper": {}, "lower": {}}
    for m in matchups:
        b = m["bracket"] or "upper"
        r = m["playoff_round"] or 1
        bracket_data[b].setdefault(r, []).append(m)
    # Attach live week scores
    week_scores_cache = {}
    for m in matchups:
        wn = m["week_number"]
        if wn not in week_scores_cache:
            week_scores_cache[wn] = db.get_week_scores(wn)
    return render_template("playoffs.html",
                           bracket_data=bracket_data,
                           week_scores=week_scores_cache)




if __name__ == "__main__":
    app.run(debug=True)
