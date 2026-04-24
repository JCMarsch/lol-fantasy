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
from scheduler import start_scheduler, recalculate_scores_for_date
from auth import login_required, admin_required, get_current_user, is_team_owner
from scoring import calc_player_points, calculate_form, calculate_scores
from helpers import SLOTS, _SLOT_RANK, _sort_roster, _champ_key, _week_range, is_roster_locked
from blueprints.auth import auth_bp

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-me-before-sharing")
app.register_blueprint(auth_bp)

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

@app.route("/draft/setup", methods=["GET"])
@login_required
def draft_setup():
    teams     = db.get_all_fantasy_teams()
    state     = draft_manager.load_state()
    # Allow ?n= to pre-select a team count; default to current team count (min 4)
    num_teams = int(request.args.get("n", max(len(teams), 4)))
    num_teams = max(4, min(10, num_teams))
    return render_template("draft_setup.html", teams=teams, state=state,
                           num_teams=num_teams)


@app.route("/draft/setup", methods=["POST"])
@admin_required
def draft_setup_post():
    num_teams = int(request.form.get("num_teams", draft_manager.NUM_TEAMS))
    num_teams = max(4, min(10, num_teams))
    team_ids = []
    for i in range(num_teams):
        owner     = request.form.get(f"owner_{i}", "").strip()
        team_name = request.form.get(f"team_{i}", "").strip()
        if not owner or not team_name:
            flash(f"Row {i+1} is incomplete — fill in both owner and team name.")
            return redirect(url_for("draft_setup"))
        try:
            db.create_fantasy_team(owner_name=owner, team_name=team_name)
        except Exception:
            pass
        ft = db.get_fantasy_team_by_name(team_name)
        if not ft:
            flash(f"Could not create team '{team_name}'.")
            return redirect(url_for("draft_setup"))
        team_ids.append(ft["id"])

    randomize  = "randomize" in request.form
    num_teams  = int(request.form.get("num_teams", len(team_ids)))
    raw_timer  = request.form.get("pick_timer", "").strip()
    pick_timer = int(raw_timer) if raw_timer else None
    # Only use the first num_teams entries
    draft_manager.init_state(team_ids[:num_teams], randomize=randomize,
                             pick_timer_seconds=pick_timer)
    db.clear_draft_picks()
    flash("Draft initialised — good luck!")
    return redirect(url_for("draft"))


@app.route("/draft")
@login_required
def draft():
    state = draft_manager.load_state()
    if not state:
        return redirect(url_for("draft_setup"))

    fantasy_teams = {ft["id"]: ft for ft in db.get_all_fantasy_teams()}

    def build_full_roster(team_id):
        picked = {row["slot"]: row for row in db.get_roster(team_id)}
        return [picked.get(s) for s in draft_manager.SLOTS]

    rosters = {tid: build_full_roster(tid) for tid in state["team_order"]}

    if state["complete"]:
        player_images = {p["player_name"]: p["image_url"] for p in db.get_all_players()}
        # {(team_id, player_name): display_pick_number} — 1-indexed
        pick_numbers = {(p["team_id"], p["player"]): p["pick_num"] + 1
                        for p in state.get("picks", [])}
        return render_template("draft.html", state=state, complete=True,
                               fantasy_teams=fantasy_teams, rosters=rosters,
                               slots=draft_manager.SLOTS,
                               player_images=player_images,
                               pick_numbers=pick_numbers)

    pick_num, current_team_id = draft_manager.current_pick_info(state)

    # Self-heal: if the team on the clock somehow has all slots filled, advance past them
    while not state["complete"]:
        _filled = db.get_team_filled_slots(current_team_id)
        if len(_filled) < len(draft_manager.SLOTS):
            break
        draft_manager.advance(state)
        pick_num, current_team_id = draft_manager.current_pick_info(state)

    if state["complete"]:
        rosters = {tid: build_full_roster(tid) for tid in state["team_order"]}
        player_images = {p["player_name"]: p["image_url"] for p in db.get_all_players()}
        pick_numbers = {(p["team_id"], p["player"]): p["pick_num"] + 1
                        for p in state.get("picks", [])}
        return render_template("draft.html", state=state, complete=True,
                               fantasy_teams=fantasy_teams, rosters=rosters,
                               slots=draft_manager.SLOTS,
                               player_images=player_images,
                               pick_numbers=pick_numbers)

    # Enforce: only the team on the clock (or admin) can see the pick form
    can_pick = is_team_owner(current_team_id)

    drafted_player_ids = set(db.get_all_drafted_player_ids())
    drafted_team_names = set(db.get_drafted_team_picks())
    filled_slots       = db.get_team_filled_slots(current_team_id)
    role_filter        = request.args.get("role", "")

    # Available players: undrafted AND can be placed in an empty slot
    def can_place(role):
        return role not in filled_slots or "Flex" not in filled_slots

    if role_filter:
        pool = db.get_players_by_role(role_filter)
    else:
        pool = db.get_all_players()
    available_players = [p for p in pool
                         if p["id"] not in drafted_player_ids and can_place(p["role"])]

    # Pro teams only available if Team slot is empty
    available_teams = (
        [t for t in db.get_pro_team_names() if t not in drafted_team_names]
        if "Team" not in filled_slots else []
    )

    upcoming = draft_manager.full_order(state)[pick_num: pick_num + 8]

    # Stats lookup for available players (keyed by player id)
    player_stats = {row["id"]: row for row in db.get_players_with_stats()}
    team_stats   = db.get_pro_team_stats()

    # Default sort: highest Pts/G first
    available_players.sort(
        key=lambda p: float(player_stats[p["id"]]["avg_pts"]) if p["id"] in player_stats else 0.0,
        reverse=True,
    )

    return render_template(
        "draft.html",
        state=state,
        complete=False,
        pick_num=pick_num,
        total_picks=len(state["team_order"]) * len(draft_manager.SLOTS),
        current_team=fantasy_teams.get(current_team_id),
        filled_slots=filled_slots,
        available_players=available_players,
        available_teams=available_teams,
        fantasy_teams=fantasy_teams,
        rosters=rosters,
        upcoming=upcoming,
        role_filter=role_filter,
        slots=draft_manager.SLOTS,
        can_pick=can_pick,
        player_stats=player_stats,
        team_stats=team_stats,
    )


@app.route("/draft/pick", methods=["POST"])
@login_required
def draft_pick():
    state = draft_manager.load_state()
    if not state or state["complete"]:
        flash("Draft is not active.")
        return redirect(url_for("draft"))
    if state.get("paused"):
        flash("Draft is paused.")
        return redirect(url_for("draft"))

    pick_num, current_team_id = draft_manager.current_pick_info(state)

    # Only the team on the clock (or admin) may submit
    if not is_team_owner(current_team_id):
        flash("It's not your turn!")
        return redirect(url_for("draft"))

    submitted_team_id = int(request.form.get("fantasy_team_id", 0))
    if submitted_team_id != current_team_id:
        flash("Team mismatch — please refresh and try again.")
        return redirect(url_for("draft"))

    team_pick = request.form.get("team_pick", "").strip()
    if team_pick:
        # Pro team pick — goes in Team slot
        filled = db.get_team_filled_slots(current_team_id)
        if "Team" in filled:
            flash("Your Team slot is already filled.")
            return redirect(url_for("draft"))
        if team_pick in db.get_drafted_team_picks():
            flash(f"{team_pick} is already drafted.")
            return redirect(url_for("draft"))
        db.set_draft_pick(current_team_id, "Team", player_id=None, team_pick=team_pick)
        db.remove_team_from_all_queues(team_pick)
        draft_manager.record_pick(state, current_team_id, team_pick, "Team")
    else:
        raw = request.form.get("player_id", "").strip()
        if not raw:
            flash("Select a player or pro team.")
            return redirect(url_for("draft"))
        player_id = int(raw)
        if player_id in db.get_all_drafted_player_ids():
            flash("That player is already drafted.")
            return redirect(url_for("draft"))
        player = db.get_player_by_id(player_id)
        slot   = db.find_slot_for_player(current_team_id, player["role"])
        if not slot:
            flash(f"No open slot for {player['player_name']} ({player['role']}) — "
                  f"your {player['role']} and Flex slots are both filled.")
            return redirect(url_for("draft"))
        db.set_draft_pick(current_team_id, slot, player_id=player_id)
        db.remove_from_all_queues(player_id)
        draft_manager.record_pick(state, current_team_id, player["player_name"], slot)

    draft_manager.advance(state)
    return redirect(url_for("draft"))


@app.route("/draft/reset", methods=["POST"])
@admin_required
def draft_reset():
    draft_manager.reset_state()
    db.clear_draft_picks()
    flash("Draft reset.")
    return redirect(url_for("draft_setup"))


@app.route("/draft/full-reset", methods=["POST"])
@admin_required
def draft_full_reset():
    """Reset draft state and all picks, but keep fantasy teams intact."""
    draft_manager.reset_state()
    db.clear_draft_picks()
    # Also clear draft queues so pre-draft queues can be rebuilt cleanly
    db.clear_all_draft_queues()
    flash("Draft fully reset — teams are intact, picks and queue cleared.")
    return redirect(url_for("draft_setup"))


@app.route("/admin/season-reset", methods=["POST"])
@admin_required
def season_reset():
    """Wipe ALL season data: scores, games, waivers, matchups, trades, draft. Keep teams/players/users."""
    draft_manager.reset_state()
    db.full_season_reset()
    flash("Full season reset complete — all game data, scores, matchups, trades, waivers, and draft cleared.")
    return redirect(url_for("admin"))


@app.route("/draft/pause", methods=["POST"])
@admin_required
def draft_pause():
    state = draft_manager.load_state()
    if state and not state.get("complete"):
        state["paused"] = True
        # Reset the pick timer so it doesn't expire while paused
        state["pick_started_at"] = None
        draft_manager.save_state(state)
        flash("Draft paused.")
    return redirect(url_for("draft"))


@app.route("/draft/resume", methods=["POST"])
@admin_required
def draft_resume():
    state = draft_manager.load_state()
    if state and not state.get("complete"):
        state["paused"] = False
        # Restart the timer from now
        from datetime import datetime, timezone
        state["pick_started_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        draft_manager.save_state(state)
        flash("Draft resumed.")
    return redirect(url_for("draft"))


@app.route("/draft/queue", methods=["GET"])
@login_required
def draft_queue_page():
    user = get_current_user()
    team_id = user.get("fantasy_team_id")
    if not team_id:
        flash("You don't have a fantasy team assigned yet.")
        return redirect(url_for("standings"))

    state       = draft_manager.load_state()
    draft_live  = state and not state.get("complete")

    queue             = db.get_draft_queue(team_id)
    queued_player_ids = {row["player_id"] for row in queue if row["player_id"]}
    queued_team_names = {row["team_pick"] for row in queue if row["team_pick"]}

    # During an active draft, hide already-drafted players/teams from the add panel.
    if draft_live:
        drafted_ids   = set(db.get_all_drafted_player_ids())
        drafted_teams = set(db.get_drafted_team_picks())
    else:
        drafted_ids   = set()
        drafted_teams = set()

    all_players    = db.get_all_players()
    unqueued       = [p for p in all_players
                      if p["id"] not in drafted_ids and p["id"] not in queued_player_ids]

    all_team_names = sorted({p["team_name"] for p in db.get_all_players()})
    unqueued_teams = [t for t in all_team_names
                      if t not in drafted_teams and t not in queued_team_names]

    return render_template("draft_queue.html",
                           queue=queue,
                           unqueued=unqueued,
                           unqueued_teams=unqueued_teams,
                           team_id=team_id,
                           draft_live=draft_live)


@app.route("/draft/queue/save", methods=["POST"])
@login_required
def draft_queue_save():
    user    = get_current_user()
    team_id = user.get("fantasy_team_id")
    if not team_id:
        flash("No team assigned.")
        return redirect(url_for("draft"))

    queue_items = request.form.getlist("queue_items")
    db.set_draft_queue(team_id, queue_items)
    flash("Queue saved.")
    return redirect(url_for("draft_queue_page"))


@app.route("/draft/autopick", methods=["POST"])
@login_required
def draft_autopick():
    """Autopick — triggered by JS timer expiry or the 'Autopick' button."""
    from datetime import datetime, timezone

    state = draft_manager.load_state()
    if not state or state["complete"]:
        return redirect(url_for("draft"))
    if state.get("paused"):
        return redirect(url_for("draft"))

    pick_num, current_team_id = draft_manager.current_pick_info(state)

    # Check whether the timer has expired (anyone may trigger once it has)
    timer_secs      = state.get("pick_timer_seconds")
    pick_started_at = state.get("pick_started_at")
    timer_expired   = False
    if timer_secs and pick_started_at:
        started  = datetime.fromisoformat(pick_started_at)
        elapsed  = (datetime.now(timezone.utc) - started).total_seconds()
        timer_expired = elapsed >= timer_secs

    if not (is_team_owner(current_team_id) or timer_expired):
        flash("It's not your turn.")
        return redirect(url_for("draft"))

    drafted_ids   = set(db.get_all_drafted_player_ids())
    drafted_teams = set(db.get_drafted_team_picks())
    pick          = db.get_best_autopick(current_team_id, drafted_ids, drafted_teams)

    if not pick:
        flash("No available players to autopick.")
        return redirect(url_for("draft"))

    if pick["type"] == "team":
        db.set_draft_pick(current_team_id, "Team",
                          player_id=None, team_pick=pick["team_pick"])
        db.remove_team_from_all_queues(pick["team_pick"])
        draft_manager.record_pick(state, current_team_id, pick["team_pick"], "Team")
    else:
        player = db.get_player_by_id(pick["player_id"])
        if not player:
            flash("Autopick failed — player not found.")
            return redirect(url_for("draft"))
        slot = db.find_slot_for_player(current_team_id, player["role"])
        if not slot:
            flash("Autopick failed — no valid slot.")
            return redirect(url_for("draft"))
        db.set_draft_pick(current_team_id, slot, player_id=pick["player_id"])
        db.remove_from_all_queues(pick["player_id"])
        draft_manager.record_pick(state, current_team_id, player["player_name"], slot)

    draft_manager.advance(state)
    return redirect(url_for("draft"))


# ── Waivers ───────────────────────────────────────────────────────────────────

@app.route("/waivers")
@login_required
def waiver_wire_page():
    user = get_current_user()
    my_team_id = user["fantasy_team_id"] if user else None

    active_waivers = db.get_active_waivers()
    free_agents    = db.get_free_agents()
    free_teams     = db.get_free_pro_teams()
    priority       = db.get_waiver_priority()
    my_claims      = db.get_pending_claims_for_team(my_team_id) if my_team_id else []
    my_roster      = db.get_roster(my_team_id) if my_team_id else []
    tx_history     = db.get_transaction_history(limit=40)

    # {slot: player_id} for current user's player slots (None = empty)
    my_slot_map  = db.get_roster_player_slots(my_team_id) if my_team_id else {}
    my_team_pick = db.get_roster_team_slot(my_team_id) if my_team_id else None
    roster_full  = sum(1 for pid in my_slot_map.values() if pid is not None) >= 6

    all_form      = db.get_all_player_form()
    roster_locked = is_roster_locked()
    my_queued = db.get_queued_moves_for_team(my_team_id) if my_team_id else []
    all_queued = db.get_all_pending_queued_moves() if (user and user["is_admin"]) else []

    # Build available player lookup: name → role
    available_info = {}
    for p in free_agents:
        available_info[p["player_name"]] = {"role": p["role"], "on_waiver": False}
    for w in active_waivers:
        if w["player_name"]:
            available_info[w["player_name"]] = {"role": w["role"], "on_waiver": True}

    # Trending: available players sorted by last-3 vs season delta
    trending = []
    for name, info in available_info.items():
        f = all_form.get(name)
        if not f:
            continue
        season_avg = float(f["season_avg"] or 0)
        last_3_avg = float(f["last_3_avg"] or 0)
        if season_avg <= 0:
            continue
        delta = round(last_3_avg - season_avg, 2)
        trending.append({"player_name": name, "season_avg": season_avg,
                         "last_3_avg": last_3_avg, "delta": delta,
                         "form_indicator": f["form_indicator"],
                         "role": info["role"], "on_waiver": info["on_waiver"]})
    hot_pickups  = sorted([t for t in trending if t["delta"] >  2.0], key=lambda x: -x["delta"])[:6]
    cold_players = sorted([t for t in trending if t["delta"] < -2.0], key=lambda x:  x["delta"])[:4]

    # Roster upgrade suggestions: for each of my roster slots, is there a better available player?
    COMPAT = waiver_wire.COMPATIBLE_SLOTS  # e.g. {'Flex': ['Top','Jungle','Mid','ADC','Support']}
    roster_upgrades = []
    if my_team_id:
        for row in my_roster:
            if row["slot"] == "Team" or not row["player_name"]:
                continue
            my_form = all_form.get(row["player_name"])
            my_l3   = float(my_form["last_3_avg"] or 0) if my_form else 0
            my_avg  = float(my_form["season_avg"] or 0) if my_form else 0
            # Find available players eligible for this slot
            eligible_slots = {row["slot"]}
            for flex_slot, roles in COMPAT.items():
                if row["slot"] in roles:
                    eligible_slots.add(flex_slot)
            candidates = [t for t in trending if t["role"] in eligible_slots or t["role"] == row["slot"]]
            if not candidates:
                continue
            best = max(candidates, key=lambda x: x["last_3_avg"])
            gain = round(best["last_3_avg"] - my_l3, 1)
            if gain >= 3.0:
                roster_upgrades.append({
                    "slot": row["slot"],
                    "current_name": row["player_name"],
                    "current_l3": my_l3,
                    "current_avg": my_avg,
                    "upgrade_name": best["player_name"],
                    "upgrade_l3": best["last_3_avg"],
                    "upgrade_avg": best["season_avg"],
                    "gain": gain,
                    "on_waiver": best["on_waiver"],
                })
    roster_upgrades.sort(key=lambda x: -x["gain"])

    # Projections for available players
    week_start, week_end = _week_range()
    try:
        lck_standings = db.get_pro_standings(lolesports_mod.LCK_LEAGUE_ID)
        standings_map = {r["team_name"]: {"wins": r["wins"] or 0, "losses": r["losses"] or 0}
                         for r in (lck_standings or [])}
        series_list, _ = lolesports_mod.get_series_states_for_week(week_start, week_end)
        cur_week_series = [dict(vars(s)) for s in series_list]
    except Exception:
        standings_map, cur_week_series = {}, []
    user_weights = {"l3": (user or {}).get("pred_weight_l3", 0.5),
                    "avg": (user or {}).get("pred_weight_avg", 0.3),
                    "vs_opp": (user or {}).get("pred_weight_vs_opp", 0.2)}
    waiver_projections = {}
    all_avail_players = [dict(r) for r in free_agents] + [dict(w) for w in active_waivers if w["player_name"]]
    for p in all_avail_players:
        pname = p.get("player_name")
        pro_team = p.get("team_name") or p.get("pro_team") or ""
        if pname and pro_team and pname not in waiver_projections:
            waiver_projections[pname] = _player_projection(
                pname, pro_team, all_form.get(pname), standings_map, cur_week_series, user_weights
            )

    avail_names = list(waiver_projections.keys())
    player_pts = db.get_player_pts_bulk(avail_names, week_start, week_end)

    return render_template(
        "waivers.html",
        active_waivers=active_waivers,
        free_agents=free_agents,
        free_teams=free_teams,
        priority=priority,
        my_claims=my_claims,
        my_roster=my_roster,
        my_team_id=my_team_id,
        my_slot_map=my_slot_map,
        my_team_pick=my_team_pick,
        roster_full=roster_full,
        compatible_slots=waiver_wire.COMPATIBLE_SLOTS,
        can_edit=bool(my_team_id),
        roster_locked=roster_locked,
        all_form=all_form,
        tx_history=tx_history,
        is_admin=bool(user and user["is_admin"]),
        my_queued=my_queued,
        all_queued=all_queued,
        describe_move=move_queue.describe_move,
        hot_pickups=hot_pickups,
        cold_players=cold_players,
        roster_upgrades=roster_upgrades,
        waiver_projections=waiver_projections,
        player_pts=player_pts,
    )


@app.route("/waivers/drop", methods=["POST"])
@login_required
def waiver_drop():
    user = get_current_user()
    if not user or (not user["fantasy_team_id"] and not user["is_admin"]):
        flash("You don't have a fantasy team.")
        return redirect(url_for("waiver_wire_page"))
    drop_type = request.form.get("drop_type", "player")

    if user["is_admin"]:
        raw_tid = request.form.get("team_id", "").strip()
        target_team_id = int(raw_tid) if raw_tid else user["fantasy_team_id"]
        if not target_team_id:
            flash("Specify which team's player to drop.")
            return redirect(url_for("waiver_wire_page"))
    else:
        target_team_id = user["fantasy_team_id"]
        if not is_team_owner(target_team_id):
            flash("You can only drop players from your own team.")
            return redirect(url_for("waiver_wire_page"))

    if is_roster_locked() and not user["is_admin"]:
        if drop_type == "team":
            team_pick = db.get_roster_team_slot(target_team_id)
            move_queue.queue_move("drop_team", target_team_id, user["id"],
                                  {"team_pick": team_pick})
            flash(f"{team_pick} drop queued — will execute Tuesday 23:59 UTC (before Wed games).")
        else:
            player_id = int(request.form.get("player_id", 0))
            move_queue.queue_move("drop", target_team_id, user["id"],
                                  {"player_id": player_id})
            player = db.get_player_by_id(player_id)
            name = player["player_name"] if player else f"Player #{player_id}"
            flash(f"{name} drop queued — will execute Tuesday 23:59 UTC (before Wed games).")
        return redirect(url_for("waiver_wire_page"))

    if drop_type == "team":
        team_pick = db.get_roster_team_slot(target_team_id)
        ok, err = waiver_wire.drop_team_pick(target_team_id)
        if ok:
            flash(f"{team_pick} dropped — 24-hour waiver period begins.")
        else:
            flash(err)
    else:
        player_id = int(request.form.get("player_id", 0))
        ok, err = waiver_wire.drop_player(target_team_id, player_id)
        if ok:
            player = db.get_player_by_id(player_id)
            flash(f"{player['player_name']} dropped — 24-hour waiver period begins.")
        else:
            flash(err)
    return redirect(request.referrer or url_for("waiver_wire_page"))


@app.route("/waivers/claim", methods=["POST"])
@login_required
def waiver_claim():
    user = get_current_user()
    if not user or not user["fantasy_team_id"]:
        flash("You don't have a fantasy team.")
        return redirect(url_for("waiver_wire_page"))
    team_id    = user["fantasy_team_id"]
    claim_type = request.form.get("claim_type", "player")

    if is_roster_locked() and not user["is_admin"]:
        if claim_type == "team":
            team_pick      = request.form.get("team_pick", "").strip()
            drop_team_pick = request.form.get("drop_team_pick", "").strip() or None
            move_queue.queue_move("waiver_claim_team", team_id, user["id"],
                                  {"team_pick": team_pick, "drop_team_pick": drop_team_pick})
            flash(f"Claim for {team_pick} queued — will execute Tuesday 23:59 UTC (before Wed games).")
        else:
            player_id      = int(request.form.get("player_id", 0))
            target_slot    = request.form.get("target_slot", "").strip()
            drop_raw       = request.form.get("drop_player_id", "").strip()
            drop_player_id = int(drop_raw) if drop_raw else None
            move_queue.queue_move("waiver_claim", team_id, user["id"], {
                "player_id": player_id, "target_slot": target_slot,
                "drop_player_id": drop_player_id,
            })
            player = db.get_player_by_id(player_id)
            name = player["player_name"] if player else f"Player #{player_id}"
            flash(f"Claim for {name} queued — will execute Tuesday 23:59 UTC (before Wed games).")
        return redirect(url_for("waiver_wire_page"))

    if claim_type == "team":
        team_pick      = request.form.get("team_pick", "").strip()
        drop_team_pick = request.form.get("drop_team_pick", "").strip() or None
        ok, err = waiver_wire.claim_waiver_team_pick(team_pick, team_id, drop_team_pick)
        if ok:
            flash(f"Claim submitted for {team_pick} — processed at midnight UTC.")
        else:
            flash(err)
    else:
        player_id      = int(request.form.get("player_id", 0))
        target_slot    = request.form.get("target_slot", "").strip()
        drop_raw       = request.form.get("drop_player_id", "").strip()
        drop_player_id = int(drop_raw) if drop_raw else None
        ok, err = waiver_wire.claim_waiver_player(player_id, team_id, target_slot, drop_player_id)
        if ok:
            player = db.get_player_by_id(player_id)
            flash(f"Claim submitted for {player['player_name']} — processed at midnight UTC.")
        else:
            flash(err)
    return redirect(url_for("waiver_wire_page"))


@app.route("/waivers/pickup", methods=["POST"])
@login_required
def waiver_pickup():
    user = get_current_user()
    if not user or not user["fantasy_team_id"]:
        flash("You don't have a fantasy team.")
        return redirect(url_for("waiver_wire_page"))
    team_id      = user["fantasy_team_id"]
    pickup_type  = request.form.get("pickup_type", "player")

    if is_roster_locked() and not user["is_admin"]:
        if pickup_type == "team":
            team_pick     = request.form.get("team_pick", "").strip()
            drop_existing = request.form.get("drop_existing") == "1"
            move_queue.queue_move("pickup_team", team_id, user["id"],
                                  {"team_pick": team_pick, "drop_existing": drop_existing})
            flash(f"{team_pick} pickup queued — will execute Tuesday 23:59 UTC (before Wed games).")
        else:
            player_id      = int(request.form.get("player_id", 0))
            target_slot    = request.form.get("target_slot", "").strip()
            drop_raw       = request.form.get("drop_player_id", "").strip()
            drop_player_id = int(drop_raw) if drop_raw else None
            move_queue.queue_move("pickup", team_id, user["id"], {
                "player_id": player_id, "target_slot": target_slot,
                "drop_player_id": drop_player_id,
            })
            player = db.get_player_by_id(player_id)
            name = player["player_name"] if player else f"Player #{player_id}"
            flash(f"{name} pickup queued — will execute Tuesday 23:59 UTC (before Wed games).")
        return redirect(url_for("waiver_wire_page"))

    if pickup_type == "team":
        team_pick     = request.form.get("team_pick", "").strip()
        drop_existing = request.form.get("drop_existing") == "1"
        ok, err = waiver_wire.pickup_free_team(team_pick, team_id, drop_existing)
        if ok:
            flash(f"{team_pick} added to your Team slot.")
        else:
            flash(err)
    else:
        player_id      = int(request.form.get("player_id", 0))
        target_slot    = request.form.get("target_slot", "").strip()
        drop_raw       = request.form.get("drop_player_id", "").strip()
        drop_player_id = int(drop_raw) if drop_raw else None
        ok, err = waiver_wire.pickup_free_agent(player_id, team_id, target_slot, drop_player_id)
        if ok:
            player = db.get_player_by_id(player_id)
            flash(f"{player['player_name']} added to your roster.")
        else:
            flash(err)
    return redirect(url_for("waiver_wire_page"))


@app.route("/waivers/cancel-claim", methods=["POST"])
@login_required
def waiver_cancel_claim():
    user = get_current_user()
    if not user or not user["fantasy_team_id"]:
        flash("You don't have a fantasy team.")
        return redirect(url_for("waiver_wire_page"))

    claim_id = int(request.form.get("claim_id", 0))
    ok, err  = waiver_wire.cancel_claim(claim_id, user["fantasy_team_id"])
    flash("Claim cancelled." if ok else err)
    return redirect(url_for("waiver_wire_page"))


@app.route("/waivers/cancel-queued", methods=["POST"])
@login_required
def cancel_queued_move():
    user = get_current_user()
    if not user:
        return redirect(url_for("waiver_wire_page"))
    move_id = int(request.form.get("move_id", 0))
    # Admins can cancel any queued move; users can only cancel their own
    team_id = None if user["is_admin"] else user["fantasy_team_id"]
    ok = db.cancel_queued_move(move_id, team_id)
    flash("Queued move cancelled." if ok else "Could not cancel — move not found or already processed.")
    return redirect(url_for("waiver_wire_page"))


# ── Trades ────────────────────────────────────────────────────────────────────

@app.route("/trades")
@login_required
def trades_page():
    all_trades = db.get_all_trades()
    # Attach player lists to each trade for the summary view
    trade_list = []
    for t in all_trades:
        players = db.get_trade_players(t["id"])
        trade_list.append({"trade": t, "players": players})
    tx_history = db.get_transaction_history(limit=40)
    return render_template("trades.html", trade_list=trade_list, tx_history=tx_history)


@app.route("/trades/offer", methods=["GET", "POST"])
@login_required
def trade_offer():
    user = get_current_user()
    if not user or not user["fantasy_team_id"]:
        flash("You need a fantasy team to offer trades.")
        return redirect(url_for("trades_page"))

    my_team_id = user["fantasy_team_id"]
    all_teams  = [t for t in db.get_all_fantasy_teams() if t["id"] != my_team_id]

    if request.method == "GET":
        target_team_id  = request.args.get("team_id")
        target_roster   = []
        target_team_pick = None
        if target_team_id:
            target_roster    = db.get_players_on_roster(int(target_team_id))
            target_team_pick = db.get_roster_team_slot(int(target_team_id))
        my_roster    = db.get_players_on_roster(my_team_id)
        my_team_pick = db.get_roster_team_slot(my_team_id)
        return render_template("trade_offer.html", all_teams=all_teams,
                               my_roster=my_roster, target_roster=target_roster,
                               my_team_pick=my_team_pick, target_team_pick=target_team_pick,
                               selected_team_id=int(target_team_id) if target_team_id else None)

    # POST — submit the offer
    receiving_id         = int(request.form.get("receiving_team_id", 0))
    offered_ids          = [int(x) for x in request.form.getlist("offered_ids")]
    requested_ids        = [int(x) for x in request.form.getlist("requested_ids")]
    offered_team_pick    = request.form.get("offered_team_pick", "").strip() or None
    requested_team_pick  = request.form.get("requested_team_pick", "").strip() or None

    ok, err = trade_engine.offer_trade(
        my_team_id, receiving_id, offered_ids, requested_ids,
        offered_team_pick=offered_team_pick,
        requested_team_pick=requested_team_pick,
    )
    if ok:
        flash("Trade offer sent!")
        return redirect(url_for("trades_page"))
    flash(err)
    return redirect(url_for("trade_offer"))


@app.route("/trades/<int:trade_id>")
@login_required
def trade_detail(trade_id):
    trade   = db.get_trade_by_id(trade_id)
    if not trade:
        flash("Trade not found.")
        return redirect(url_for("trades_page"))
    players = db.get_trade_players(trade_id)
    votes   = db.get_trade_votes(trade_id)
    user    = get_current_user()
    my_team_id   = user["fantasy_team_id"] if user else None
    can_respond  = (my_team_id == trade["receiving_team_id"] and trade["status"] == "pending")
    eligible_vote = (
        my_team_id and
        trade["status"] == "accepted" and
        my_team_id not in (trade["offering_team_id"], trade["receiving_team_id"]) and
        not db.has_voted(trade_id, my_team_id)
    )
    veto_count    = sum(1 for v in votes if v["vote"] == "veto")
    return render_template("trade_detail.html", trade=trade, players=players,
                           votes=votes, can_respond=can_respond,
                           eligible_vote=eligible_vote, veto_count=veto_count,
                           veto_threshold=trade_engine.VETO_THRESHOLD,
                           current_user_is_admin=bool(user and user["is_admin"]))


@app.route("/trades/<int:trade_id>/respond", methods=["POST"])
@login_required
def trade_respond(trade_id):
    user = get_current_user()
    if not user or not user["fantasy_team_id"]:
        flash("No team assigned.")
        return redirect(url_for("trade_detail", trade_id=trade_id))
    accept = request.form.get("action") == "accept"
    ok, err = trade_engine.respond_to_trade(trade_id, user["fantasy_team_id"], accept)
    flash("Trade accepted — veto window open for 24 hours." if (ok and accept)
          else "Trade rejected." if ok else err)
    return redirect(url_for("trade_detail", trade_id=trade_id))


@app.route("/trades/<int:trade_id>/veto", methods=["POST"])
@login_required
def trade_veto(trade_id):
    user = get_current_user()
    if not user or not user["fantasy_team_id"]:
        flash("No team assigned.")
        return redirect(url_for("trade_detail", trade_id=trade_id))
    vote = request.form.get("vote", "approve")
    ok, err = trade_engine.cast_veto_vote(trade_id, user["fantasy_team_id"], vote)
    flash(f"Vote cast: {vote}." if ok else err)
    return redirect(url_for("trade_detail", trade_id=trade_id))


# ── Notifications ──────────────────────────────────────────────────────────────

@app.route("/account", methods=["GET", "POST"])
@login_required
def account():
    user = get_current_user()
    if request.method == "POST":
        action = request.form.get("action")

        if action == "username":
            new_username = request.form.get("username", "").strip()
            if not new_username:
                flash("Username cannot be empty.")
            elif new_username == user["username"]:
                flash("That's already your username.")
            else:
                ok, err = db.update_username(user["id"], new_username)
                if ok:
                    session["username"] = new_username
                    flash("Username updated.")
                else:
                    flash("Username already taken.")

        elif action == "password":
            current = request.form.get("current_password", "")
            new_pw  = request.form.get("new_password", "")
            confirm = request.form.get("confirm_password", "")
            db_user = db.get_user_by_username(user["username"])
            if not check_password_hash(db_user["password_hash"], current):
                flash("Current password is incorrect.")
            elif len(new_pw) < 6:
                flash("New password must be at least 6 characters.")
            elif new_pw != confirm:
                flash("Passwords do not match.")
            else:
                db.update_password(user["id"], generate_password_hash(new_pw))
                flash("Password updated.")

        elif action == "team_name":
            new_name = request.form.get("team_name", "").strip()
            team_id  = user.get("fantasy_team_id")
            if not team_id:
                flash("No team assigned to your account.")
            elif not new_name:
                flash("Team name cannot be empty.")
            else:
                ok, err = db.update_team_name(team_id, new_name)
                if ok:
                    flash("Team name updated.")
                else:
                    flash("Could not update team name.")

        elif action == "projection_weights":
            try:
                w_l3  = float(request.form.get("w_l3",  0.5))
                w_avg = float(request.form.get("w_avg", 0.3))
                w_opp = float(request.form.get("w_opp", 0.2))
            except ValueError:
                flash("Invalid weight values.")
            else:
                total = w_l3 + w_avg + w_opp
                if total <= 0:
                    flash("Weights must sum to a positive number.")
                else:
                    w_l3 = round(w_l3 / total, 4)
                    w_avg = round(w_avg / total, 4)
                    w_opp = round(1.0 - w_l3 - w_avg, 4)
                    db.update_user_weights(user["id"], w_l3, w_avg, w_opp)
                    session["pred_weight_l3"]     = w_l3
                    session["pred_weight_avg"]    = w_avg
                    session["pred_weight_vs_opp"] = w_opp
                    flash("Prediction weights updated.")

        return redirect(url_for("account"))

    team = db.get_fantasy_team(user["fantasy_team_id"]) if user.get("fantasy_team_id") else None
    return render_template("account.html", user=user, team=team)


@app.route("/notifications")
@login_required
def notifications_page():
    user = get_current_user()
    if not user or not user["fantasy_team_id"]:
        flash("No team assigned.")
        return redirect(url_for("standings"))
    items = db.get_notifications_for_team(user["fantasy_team_id"])
    db.mark_all_read(user["fantasy_team_id"])
    return render_template("notifications.html", notifications=items)


# ── Schedule / Matchups ───────────────────────────────────────────────────────

@app.route("/schedule")
@login_required
def schedule():
    current_week  = matchup_engine.get_current_week_number()
    grouped       = matchup_engine.get_schedule_grouped()
    has_schedule  = db.has_schedule()
    week_offset   = db.get_schedule_week_offset()   # ISO week of Week 1
    return render_template("schedule.html", grouped=grouped,
                           current_week=current_week, has_schedule=has_schedule,
                           week_offset=week_offset)


@app.route("/lck")
@login_required
def lck_results():
    from itertools import groupby
    games = db.get_lck_games()
    grouped = []
    for date_key, date_games in groupby(games, key=lambda r: r["date"]):
        grouped.append((date_key, list(date_games)))
    return render_template("lck_results.html", grouped=grouped)


@app.route("/lck/schedule")
@login_required
def lck_schedule():
    from itertools import groupby

    upcoming = db.get_upcoming_pro_schedule(lolesports_mod.LCK_LEAGUE_ID, limit=30)
    recent   = db.get_recent_pro_schedule(lolesports_mod.LCK_LEAGUE_ID, limit=10)

    def _day(row):
        # start_time is ISO8601 (e.g. "2026-04-17T08:00:00Z") — first 10 chars = YYYY-MM-DD
        return (row["start_time"] or "")[:10]
    upcoming_grouped = [(day, list(items)) for day, items in groupby(upcoming, key=_day)]

    last_refreshed = db.get_pro_schedule_last_refresh()
    return render_template(
        "lck_schedule.html",
        upcoming_grouped=upcoming_grouped,
        recent=recent,
        last_refreshed=(last_refreshed[:16].replace("T", " ") if last_refreshed else None),
    )


@app.route("/lck/standings")
@login_required
def lck_standings():
    standings = db.get_pro_standings(lolesports_mod.LCK_LEAGUE_ID)
    stage_name = standings[0]["stage_name"] if standings else None
    last_refreshed = standings[0]["last_refreshed"] if standings else None
    return render_template(
        "lck_standings.html",
        standings=standings,
        stage_name=stage_name,
        last_refreshed=(last_refreshed[:16].replace("T", " ") if last_refreshed else None),
    )


@app.route("/lck/game/<path:base_game_id>")
@login_required
def lck_game_detail(base_game_id):
    from scoring import calc_player_points
    ROLE_ORDER = ["Top", "Jungle", "Mid", "ADC", "Support"]
    rows = db.get_lck_game_detail(base_game_id)
    if not rows:
        flash("Game not found.")
        return redirect(url_for("lck_results"))

    # Derive the two team names from the rows themselves
    teams = sorted({r["team_name"] for r in rows})
    team_a = teams[0] if len(teams) > 0 else ""
    team_b = teams[1] if len(teams) > 1 else ""

    team_a_map = {}
    team_b_map = {}
    for r in rows:
        role = r["role"] or "Unknown"
        pts  = calc_player_points(r["kills"], r["deaths"], r["assists"], r["cs"], r["win"])
        entry = dict(r) | {"pts": pts}
        if r["team_name"] == team_a:
            team_a_map[role] = entry
        else:
            team_b_map[role] = entry

    lanes = [
        {"role": role, "a": team_a_map.get(role), "b": team_b_map.get(role)}
        for role in ROLE_ORDER
    ]
    team_a_win = bool(team_a_map) and any(
        entry.get("win") for entry in team_a_map.values()
    )
    # find game date from rows
    game_date = rows[0]["date"] if rows else ""
    game_num  = rows[0]["series_game_number"] if rows else 1
    return render_template(
        "lck_game_detail.html",
        game_date=game_date, game_num=game_num,
        team_a=team_a, team_b=team_b,
        team_a_win=team_a_win,
        lanes=lanes,
        base_game_id=base_game_id,
    )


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

    def _e_games(ta, tb, best_of, wins_a=0, wins_b=0):
        st_a = standings_map.get(ta, {})
        st_b = standings_map.get(tb, {})
        ma = (st_a.get("wins") or 0) + (st_a.get("losses") or 0)
        mb = (st_b.get("wins") or 0) + (st_b.get("losses") or 0)
        p = projections.team_win_probability(
            st_a.get("wins") or 0, ma, st_b.get("wins") or 0, mb
        )
        if tb == pro_team:
            p = 1.0 - p
        return projections.expected_games_remaining(best_of or 3, wins_a, wins_b, p)

    e_week = sum(
        _e_games(s["team_a"], s["team_b"], s.get("best_of", 3),
                 s.get("wins_a", 0), s.get("wins_b", 0))
        for s in cur_week_series
        if pro_team in (s["team_a"], s["team_b"])
    )
    e_ros = sum(
        _e_games(r["team_a"], r["team_b"], r.get("best_of") or 3)
        for r in upcoming_all
    )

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

    def _e_games(ta, tb, best_of, wins_a=0, wins_b=0):
        st_a = standings_map.get(ta, {})
        st_b = standings_map.get(tb, {})
        ma = (st_a.get("wins") or 0) + (st_a.get("losses") or 0)
        mb = (st_b.get("wins") or 0) + (st_b.get("losses") or 0)
        p = projections.team_win_probability(
            st_a.get("wins") or 0, ma, st_b.get("wins") or 0, mb
        )
        if tb == pro_team:
            p = 1.0 - p
        return projections.expected_games_remaining(best_of or 3, wins_a, wins_b, p)

    e_week = sum(
        _e_games(s["team_a"], s["team_b"], s.get("best_of", 3),
                 s.get("wins_a", 0), s.get("wins_b", 0))
        for s in cur_week_series
        if pro_team in (s["team_a"], s["team_b"])
    )
    e_ros = sum(
        _e_games(r["team_a"], r["team_b"], r.get("best_of") or 3)
        for r in upcoming_all
    )

    return {
        "ppg":        avg_pts,
        "ppw":        round(avg_pts * e_week, 1),
        "ros":        round(avg_pts * e_ros, 1),
        "next_opp":   next_opp,
        "vs_opp_avg": None,
    }


def _build_debrief(matchup, home_scores, away_scores, all_form, week_num, games_this_week=None, week_start=None, week_end=None):
    """
    Build a debrief dict for a completed matchup.
    Returns None if the matchup is not completed or lacks score data.
    Includes: narrative, MVP/over/underperformer, per-player bars,
    acquisition breakdown, slot comparison, consistency scores, league context.
    """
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

    # Per-player game stats for the week (kills/assists/deaths/cs)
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

    def _enrich(rows, team_name):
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

    winner_enriched = _enrich(winner_rows, winner_name)
    loser_enriched  = _enrich(loser_rows,  loser_name)
    all_enriched    = winner_enriched + loser_enriched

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

    # Build narrative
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

    # Acquisition breakdown
    def _acq_breakdown(enriched, team_id):
        acq = db.get_roster_acquisition_types(team_id)
        totals = {"draft": 0.0, "waiver": 0.0, "trade": 0.0}
        counts = {"draft": 0, "waiver": 0, "trade": 0}
        for p in enriched:
            if not p["player_name"]:
                continue
            # match by player_id isn't available here, so look up player_id via roster
            roster = db.get_roster(team_id)
            pid  = next((r["player_id"] for r in roster if r["player_name"] == p["player_name"]), None)
            pick = next((r["team_pick"] for r in roster if r["team_pick"] == p["player_name"]), None)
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

    home_acq_totals, home_acq_counts = _acq_breakdown(
        winner_enriched if winner_id == home_id else loser_enriched, matchup["home_team_id"])
    away_acq_totals, away_acq_counts = _acq_breakdown(
        winner_enriched if winner_id != home_id else loser_enriched, matchup["away_team_id"])

    # Slot-by-slot comparison (which team won each position)
    slot_order = ["Top", "Jungle", "Mid", "ADC", "Support", "Flex", "Team"]
    home_by_slot = {p["slot"]: p["pts"] for p in (winner_enriched if winner_id == home_id else loser_enriched)}
    away_by_slot = {p["slot"]: p["pts"] for p in (winner_enriched if winner_id != home_id else loser_enriched)}
    slot_comparison = []
    for slot in slot_order:
        hp = home_by_slot.get(slot)
        ap = away_by_slot.get(slot)
        if hp is None and ap is None:
            continue
        hp = hp or 0.0
        ap = ap or 0.0
        slot_comparison.append({
            "slot": slot,
            "home_pts": hp,
            "away_pts": ap,
            "home_won": hp > ap,
            "away_won": ap > hp,
        })

    # Consistency: players who met or beat their season average
    def _consistency(enriched):
        met = sum(1 for p in enriched if p["delta"] is not None and p["delta"] >= 0 and p["player_name"])
        total = sum(1 for p in enriched if p["delta"] is not None and p["player_name"])
        return met, total

    winner_met, winner_total = _consistency(winner_enriched)
    loser_met,  loser_total  = _consistency(loser_enriched)

    home_games = sum(1 for p in (winner_enriched if winner_id == home_id else loser_enriched) if p["pts"] > 0)
    away_games = sum(1 for p in (winner_enriched if winner_id != home_id else loser_enriched) if p["pts"] > 0)

    # League context
    all_teams    = db.get_all_fantasy_teams()
    week_scores  = db.get_week_scores(week_num)
    all_scores   = sorted(
        [{"team_id": t["id"], "team_name": t["team_name"],
          "pts": week_scores.get(t["id"], 0.0)} for t in all_teams],
        key=lambda x: -x["pts"]
    )
    home_rank = next((i+1 for i, s in enumerate(all_scores) if s["team_id"] == matchup["home_team_id"]), None)
    away_rank = next((i+1 for i, s in enumerate(all_scores) if s["team_id"] == matchup["away_team_id"]), None)

    # Schedule luck: how many matchups would each team have won vs every other team
    home_pts_val = float(matchup["home_points"] or 0)
    away_pts_val = float(matchup["away_points"] or 0)
    home_luck_wins = sum(1 for s in all_scores
                         if s["team_id"] != matchup["home_team_id"] and home_pts_val > s["pts"])
    away_luck_wins = sum(1 for s in all_scores
                         if s["team_id"] != matchup["away_team_id"] and away_pts_val > s["pts"])
    num_other = len(all_scores) - 1

    # Season trend: weekly scores for both teams
    home_trend = [{"week": r["week_number"], "pts": float(r["total_points"])}
                  for r in db.get_all_week_scores_for_team(matchup["home_team_id"])]
    away_trend = [{"week": r["week_number"], "pts": float(r["total_points"])}
                  for r in db.get_all_week_scores_for_team(matchup["away_team_id"])]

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


@app.route("/matchup/<int:matchup_id>")
@login_required
def matchup_detail(matchup_id):
    matchup = db.get_matchup_by_id(matchup_id)
    if not matchup:
        flash("Matchup not found.")
        return redirect(url_for("schedule"))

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
    debrief = _build_debrief(matchup, home_scores, away_scores, all_form, week_num, games_this_week, week_start, week_end)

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


def _current_week_number():
    """Return the matchup week_number whose date range contains today, or None."""
    today = str(date.today())
    for wn in db.get_distinct_schedule_weeks():
        w_start, w_end = matchup_engine.week_date_range(wn)
        if w_start <= today <= w_end:
            return wn
    return None


@app.route("/current-matchup")
@login_required
def current_matchup():
    my_team_id = session.get("fantasy_team_id")
    if not my_team_id:
        flash("No fantasy team assigned.")
        return redirect(url_for("schedule"))
    week_num = _current_week_number()
    if week_num is None:
        flash("No active matchup week found.")
        return redirect(url_for("schedule"))
    matchups = db.get_matchups_for_week(week_num)
    for m in matchups:
        if m["home_team_id"] == my_team_id or m["away_team_id"] == my_team_id:
            return redirect(url_for("matchup_detail", matchup_id=m["id"]))
    flash("No matchup found for the current week.")
    return redirect(url_for("schedule"))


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

@app.route("/admin")
@admin_required
def admin():
    return render_template("admin.html",
                           users=db.get_all_users(),
                           fantasy_teams=db.get_all_fantasy_teams(),
                           prod_url=os.environ.get("PROD_URL", ""))


@app.route("/admin/league-settings", methods=["GET", "POST"])
@admin_required
def admin_league_settings():
    if request.method == "POST":
        f = request.form
        old_settings = db.get_league_settings()

        playoffs_enabled = "1" if f.get("playoffs_enabled") else "0"
        settings = {
            "kill_pts":            f.get("kill_pts", "3.0"),
            "death_pts":           f.get("death_pts", "-1.0"),
            "assist_pts":          f.get("assist_pts", "1.5"),
            "cs_per_10_pts":       f.get("cs_per_10_pts", "0.5"),
            "win_bonus_pts":       f.get("win_bonus_pts", "2.0"),
            "team_win_pts":        f.get("team_win_pts", "5.0"),
            "baron_pts":           f.get("baron_pts", "1.0"),
            "dragon_pts":          f.get("dragon_pts", "1.0"),
            "clean_sweep_pts":     f.get("clean_sweep_pts", "3.0"),
            "perfect_game_pts":    f.get("perfect_game_pts", "5.0"),
            "lock_day":            f.get("lock_day", "1"),
            "lock_hour_utc":       f.get("lock_hour_utc", "22"),
            "unlock_hour_utc":     f.get("unlock_hour_utc", "22"),
            "waiver_window_hours": f.get("waiver_window_hours", "24"),
            "season_start_date":   f.get("season_start_date", ""),
            "playoffs_enabled":    playoffs_enabled,
            "playoff_start_week":  f.get("playoff_start_week", ""),
            "csv_url":             f.get("csv_url", ""),
        }

        was_enabled = old_settings.get("playoffs_enabled") == "1"
        now_enabled = playoffs_enabled == "1"

        db.set_league_settings(settings)
        scoring_module.apply_weights(settings)

        # Handle playoff toggle transitions
        if now_enabled and not was_enabled:
            start_week_str = settings["playoff_start_week"]
            if start_week_str:
                start_week = int(start_week_str)
            else:
                start_week = matchup_engine.get_current_week_number() + 1
            week_start, week_end = _week_range()
            season_start = settings.get("season_start_date") or None
            rows = db.get_standings_with_weekly(week_start, week_end, season_start)
            ranked = matchup_engine.rank_standings(list(rows))
            seeded_ids = [r["id"] for r in ranked]
            n = matchup_engine.generate_playoff_bracket(start_week, seeded_ids)
            flash(f"Playoffs enabled — {n} Round 1 bracket matchup(s) generated from current standings.")
        elif was_enabled and not now_enabled:
            completed = db.count_completed_playoff_matchups()
            if completed > 0:
                db.set_league_settings({"playoffs_enabled": "1"})
                flash("Cannot disable playoffs — completed bracket matches exist. Use Full Season Reset to start over.", "error")
            else:
                db.delete_all_playoff_matchups()
                flash("Playoffs disabled — pending bracket removed.")

        if f.get("recalculate"):
            conn = db.get_db()
            dates = [r["date"] for r in conn.execute(
                "SELECT DISTINCT date FROM game_results ORDER BY date"
            ).fetchall()]
            conn.close()
            for d in dates:
                calculate_scores(d)
            flash(f"Settings saved and scores recalculated across {len(dates)} date(s).")
        elif not (now_enabled and not was_enabled) and not (was_enabled and not now_enabled):
            flash("League settings saved.")
        return redirect(url_for("admin_league_settings"))

    settings = db.get_league_settings()

    # Season length suggester
    import math as _math
    from datetime import date as _date
    playoff_suggestion = None
    try:
        upcoming = db.get_upcoming_pro_schedule(lolesports_mod.LCK_LEAGUE_ID, limit=200)
        iso_weeks = sorted({
            _date.fromisoformat(r["start_time"][:10]).isocalendar()[1]
            for r in upcoming
        })
        num_teams = len(db.get_all_fantasy_teams())
        if iso_weeks and num_teams >= 2:
            bracket_size = _math.ceil(num_teams / 2)
            playoff_weeks = max(1, _math.ceil(_math.log2(bracket_size))) if bracket_size > 1 else 1
            last_regular_week = iso_weeks[-1] - playoff_weeks
            playoff_suggestion = {
                "remaining_weeks": len(iso_weeks),
                "num_teams": num_teams,
                "bracket_size": bracket_size,
                "playoff_weeks": playoff_weeks,
                "last_regular_week": last_regular_week,
                "playoff_start_week": last_regular_week + 1,
            }
    except Exception:
        pass

    return render_template("admin_league_settings.html", settings=settings,
                           playoff_suggestion=playoff_suggestion)


@app.route("/admin/refresh", methods=["POST"])
@admin_required
def admin_refresh():
    try:
        total = fetcher.run_daily_fetch()
    except Exception as exc:
        flash(f"Fetch failed: {exc}", "error")
        return redirect(url_for("admin"))
    if total:
        flash(f"Fetched {total} new rows. Scores recalculated.")
    else:
        flash("No new data found.")
    return redirect(url_for("admin"))


@app.route("/admin/refresh-lck-schedule", methods=["POST"])
@admin_required
def admin_refresh_lck_schedule():
    try:
        schedule_rows = lolesports_mod.refresh_schedule()
        standings_rows = lolesports_mod.refresh_pro_standings()
        flash(f"LCK schedule refreshed — {schedule_rows} match(es), {standings_rows} standing(s) updated.")
    except Exception as exc:
        flash(f"LCK schedule refresh failed: {exc}", "error")
    return redirect(url_for("admin"))


@app.route("/admin/export-db")
def export_db():
    """Stream the database file — used by staging to restore from prod."""
    secret = os.environ.get("RESTORE_SECRET")
    if not secret:
        abort(404)
    if request.headers.get("X-Restore-Secret") != secret:
        abort(403)
    db_path = os.environ.get("DATABASE_PATH", "lol_fantasy.db")
    return send_file(db_path, as_attachment=True, download_name="lol_fantasy.db", mimetype="application/octet-stream")


@app.route("/admin/restore-from-prod", methods=["POST"])
@admin_required
def admin_restore_from_prod():
    """Download prod DB and replace the local DB — staging only."""
    prod_url = os.environ.get("PROD_URL", "").rstrip("/")
    secret = os.environ.get("RESTORE_SECRET")
    if not prod_url or not secret:
        flash("PROD_URL or RESTORE_SECRET not configured.", "error")
        return redirect(url_for("admin"))
    import requests as _requests, tempfile, shutil
    try:
        resp = _requests.get(
            f"{prod_url}/admin/export-db",
            headers={"X-Restore-Secret": secret},
            timeout=60,
            stream=True,
        )
        resp.raise_for_status()
        db_path = os.environ.get("DATABASE_PATH", "lol_fantasy.db")
        tmp_path = db_path + ".restore_tmp"
        with open(tmp_path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=65536):
                f.write(chunk)
        os.replace(tmp_path, db_path)
        flash("Database restored from production. Redirecting to login — please sign in again.")
        session.clear()
        return redirect(url_for("auth.login"))
    except Exception as exc:
        flash(f"Restore failed: {exc}", "error")
        return redirect(url_for("admin"))


@app.route("/admin/fetch-images", methods=["POST"])
@admin_required
def admin_fetch_images():
    summary = fetcher.fetch_images()
    errors  = summary.get("errors", [])
    if errors:
        flash(f"Image fetch errors: {'; '.join(errors)}", "error")
    else:
        flash(
            f"Images updated — {summary['players_updated']} player photo(s), "
            f"{summary['teams_updated']} team logo(s)."
        )
    return redirect(url_for("admin"))


@app.route("/admin/add-team", methods=["POST"])
@admin_required
def admin_add_team():
    db.create_fantasy_team(
        owner_name=request.form["owner_name"].strip(),
        team_name=request.form["team_name"].strip(),
    )
    flash(f"Fantasy team '{request.form['team_name']}' created.")
    return redirect(url_for("admin"))


@app.route("/admin/teams/<int:team_id>/rename", methods=["POST"])
@admin_required
def admin_rename_team(team_id):
    new_name = request.form.get("team_name", "").strip()
    if not new_name:
        flash("Team name cannot be empty.")
        return redirect(url_for("admin"))
    ok, err = db.update_team_name(team_id, new_name)
    if ok:
        flash(f"Team renamed to '{new_name}'.")
    else:
        flash(f"Could not rename team: {err}")
    return redirect(url_for("admin"))


@app.route("/admin/teams/<int:team_id>/delete", methods=["POST"])
@admin_required
def admin_delete_team(team_id):
    try:
        db.delete_fantasy_team(team_id)
        flash("Fantasy team deleted.")
    except ValueError as e:
        flash(str(e))
    return redirect(url_for("admin"))


@app.route("/admin/add-player", methods=["POST"])
@admin_required
def admin_add_player():
    db.upsert_player(
        player_name=request.form["player_name"].strip(),
        team_name=request.form["team_name"].strip(),
        role=request.form["role"],
        image_url=request.form.get("image_url", "").strip() or None,
        region=request.form.get("region", "LCK").strip() or "LCK",
    )
    flash(f"Player '{request.form['player_name']}' saved.")
    return redirect(url_for("admin"))


@app.route("/admin/add-result", methods=["POST"])
@admin_required
def admin_add_result():
    f = request.form
    game_date = f["date"]
    inserted = fetcher.ingest_result(
        game_date=game_date,
        player_name=f["player_name"].strip(),
        team_name=f["team_name"].strip(),
        kills=int(f.get("kills", 0)),
        deaths=int(f.get("deaths", 0)),
        assists=int(f.get("assists", 0)),
        cs=int(f.get("cs", 0)),
        win="win" in f,
        first_blood="first_blood" in f,
        barons=int(f.get("barons", 0)),
        dragons=int(f.get("dragons", 0)),
        game_id=f.get("game_id", "").strip() or None,
    )
    if inserted:
        flash("Result added and scores recalculated.")
    else:
        flash("Duplicate game_id — result not added.")
    return redirect(url_for("admin"))


@app.route("/draft/recap")
@login_required
def draft_recap():
    state = draft_manager.load_state()
    if not state:
        flash("Draft has not taken place yet.")
        return redirect(url_for("standings"))

    fantasy_teams = {ft["id"]: ft for ft in db.get_all_fantasy_teams()}
    n_teams       = len(state.get("team_order", [1]))
    pick_records  = state.get("picks", [])

    # Build pick list with season totals
    picks = []
    conn  = db.get_db()
    for record in pick_records:
        pick_num    = record["pick_num"]
        team_id     = record["team_id"]
        slot        = record["slot"]
        player_name = record["player"]

        total_pts_row = conn.execute(
            "SELECT ROUND(SUM(points),2) AS total FROM fantasy_scores WHERE player_name = ?",
            (player_name,)
        ).fetchone()
        season_pts = (total_pts_row["total"] or 0.0) if total_pts_row else 0.0

        # Resolve role from players table
        p_row = conn.execute(
            "SELECT role FROM players WHERE player_name = ?", (player_name,)
        ).fetchone()
        if p_row:
            role = p_row["role"]
        elif slot == "Team":
            role = "Team"
        else:
            role = slot

        picks.append({
            "pick_num":   pick_num + 1,
            "round":      pick_num // n_teams + 1,
            "team_id":    team_id,
            "team":       fantasy_teams.get(team_id),  # may be None if team was deleted
            "slot":       slot,
            "player":     player_name,
            "role":       role,
            "season_pts": season_pts,
        })
    conn.close()

    if not picks:
        flash("No picks recorded yet.")
        return redirect(url_for("standings"))

    all_pts    = [p["season_pts"] for p in picks if p["slot"] != "Team"]
    max_pts    = max(all_pts) if all_pts else 0
    min_pts    = min(all_pts) if all_pts else 0
    median_pts = sorted(all_pts)[len(all_pts)//2] if all_pts else 0

    # Best value: highest pts relative to pick position (late pick who outscored median most)
    def value_score(p):
        if p["slot"] == "Team":
            return -999
        return p["season_pts"] - (median_pts * (1 - (p["pick_num"] / len(picks)) * 0.5))
    best_pick = max(picks, key=value_score) if picks else None

    # Biggest reach: early pick who scored below median
    def reach_score(p):
        if p["slot"] == "Team" or p["season_pts"] >= median_pts:
            return -999
        return -(p["pick_num"])  # earlier pick number = bigger reach
    reach_candidates = [p for p in picks if p["slot"] != "Team" and p["season_pts"] < median_pts]
    biggest_reach = min(reach_candidates, key=lambda p: p["pick_num"]) if reach_candidates else None

    # Per-team draft grade
    team_pts = {}
    for p in picks:
        tid = p["team_id"]
        team_pts.setdefault(tid, []).append(p["season_pts"])
    avg_total = sum(sum(v) for v in team_pts.values()) / len(team_pts) if team_pts else 1
    team_grades = {
        tid: {"total": round(sum(pts), 2), "grade": round(sum(pts) / avg_total * 100, 1)}
        for tid, pts in team_pts.items()
    }

    return render_template("draft_recap.html", picks=picks, max_pts=max_pts,
                           min_pts=min_pts, best_pick=best_pick,
                           biggest_reach=biggest_reach, team_grades=team_grades,
                           fantasy_teams=fantasy_teams)


@app.route("/recap")
@login_required
def season_recap():
    import math

    def stdev(values):
        if len(values) < 2:
            return 0.0
        mean = sum(values) / len(values)
        return math.sqrt(sum((x - mean) ** 2 for x in values) / len(values))

    teams   = db.get_all_fantasy_teams()
    players = db.get_all_players()

    # ── Team awards ───────────────────────────────────────────────────────────
    conn = db.get_db()

    # Champion
    champ_row = conn.execute("""
        SELECT ft.team_name, ROUND(SUM(fs.points),2) AS total
        FROM fantasy_scores fs JOIN fantasy_teams ft ON fs.fantasy_team_id = ft.id
        GROUP BY fs.fantasy_team_id ORDER BY total DESC LIMIT 1
    """).fetchone()

    # Most consistent — lowest stdev of weekly totals
    week_rows = conn.execute("""
        SELECT fantasy_team_id, total_points FROM week_scores
    """).fetchall()
    conn.close()

    team_weekly = {}
    for r in week_rows:
        team_weekly.setdefault(r["fantasy_team_id"], []).append(r["total_points"])
    consistent_team = min(
        [(tid, stdev(pts)) for tid, pts in team_weekly.items() if len(pts) >= 2],
        key=lambda x: x[1], default=None
    )
    consistent_team_name = None
    consistent_stdev     = None
    if consistent_team:
        t = db.get_fantasy_team(consistent_team[0])
        consistent_team_name = t["team_name"]
        consistent_stdev     = round(consistent_team[1], 2)

    # Best trade
    conn = db.get_db()
    completed_trades = conn.execute(
        "SELECT * FROM trades WHERE status = 'completed'"
    ).fetchall()
    conn.close()

    trade_gains = {}
    for trade in completed_trades:
        players_in_trade = db.get_trade_players(trade["id"])
        resolve_date     = (trade["resolved_at"] or "")[:10]

        def points_after(pid, team_id):
            conn = db.get_db()
            player = db.get_player_by_id(pid)
            if not player:
                conn.close()
                return 0.0
            row = conn.execute("""
                SELECT ROUND(COALESCE(SUM(points),0),2) AS total FROM fantasy_scores
                WHERE player_name = ? AND fantasy_team_id = ? AND date > ?
            """, (player["player_name"], team_id, resolve_date)).fetchone()
            conn.close()
            return row["total"] if row else 0.0

        for p in players_in_trade:
            if not p["player_id"]:
                continue  # skip team-pick rows (no per-player scoring)
            if p["direction"] == "offered":
                gain = points_after(p["player_id"], trade["receiving_team_id"])
                trade_gains[trade["receiving_team_id"]] = \
                    trade_gains.get(trade["receiving_team_id"], 0) + gain
                loss = points_after(p["player_id"], trade["offering_team_id"])
                trade_gains[trade["offering_team_id"]] = \
                    trade_gains.get(trade["offering_team_id"], 0) - loss
            else:
                gain = points_after(p["player_id"], trade["offering_team_id"])
                trade_gains[trade["offering_team_id"]] = \
                    trade_gains.get(trade["offering_team_id"], 0) + gain
                loss = points_after(p["player_id"], trade["receiving_team_id"])
                trade_gains[trade["receiving_team_id"]] = \
                    trade_gains.get(trade["receiving_team_id"], 0) - loss

    best_trade_team = None
    best_trade_gain = None
    if trade_gains:
        best_tid  = max(trade_gains, key=trade_gains.get)
        best_trade_team = db.get_fantasy_team(best_tid)["team_name"]
        best_trade_gain = round(trade_gains[best_tid], 2)

    # Waiver Wire King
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
        row = conn.execute("""
            SELECT ROUND(COALESCE(SUM(points),0),2) AS total FROM fantasy_scores
            WHERE player_name = ? AND fantasy_team_id = ? AND date > ?
        """, (player["player_name"], claim["claiming_team_id"], claim_date)).fetchone()
        conn.close()
        pts = row["total"] if row else 0.0
        waiver_gains[claim["claiming_team_id"]] = waiver_gains.get(claim["claiming_team_id"], 0) + pts

    waiver_king_name = None
    waiver_king_pts  = None
    if waiver_gains:
        wk_tid = max(waiver_gains, key=waiver_gains.get)
        waiver_king_name = db.get_fantasy_team(wk_tid)["team_name"]
        waiver_king_pts  = round(waiver_gains[wk_tid], 2)

    # ── Player awards ─────────────────────────────────────────────────────────
    best_game_pts    = None
    best_game_player = None
    best_game_date   = None
    highest_overall_player = None
    highest_overall_pts    = None

    conn = db.get_db()
    # Highest single game
    game_row = conn.execute("""
        SELECT player_name, date, kills, deaths, assists, cs, win FROM game_results
        WHERE player_name != team_name ORDER BY rowid
    """).fetchall()

    best_game_score = -999
    for g in game_row:
        pts = calc_player_points(g["kills"], g["deaths"], g["assists"], g["cs"], g["win"])
        if pts > best_game_score:
            best_game_score  = pts
            best_game_pts    = pts
            best_game_player = g["player_name"]
            best_game_date   = g["date"]

    # Highest scoring overall
    top_player_row = conn.execute("""
        SELECT player_name, ROUND(SUM(points),2) AS total
        FROM fantasy_scores WHERE player_name != ''
        GROUP BY player_name ORDER BY total DESC LIMIT 1
    """).fetchone()
    conn.close()
    if top_player_row:
        highest_overall_player = top_player_row["player_name"]
        highest_overall_pts    = top_player_row["total"]

    # Most improved — first half vs second half of season
    all_dates = sorted({g["date"] for g in game_row})
    mid_date  = all_dates[len(all_dates)//2] if all_dates else None
    most_improved_player = None
    most_improved_delta  = None
    if mid_date:
        player_games = {}
        for g in game_row:
            pts = calc_player_points(g["kills"], g["deaths"], g["assists"], g["cs"], g["win"])
            player_games.setdefault(g["player_name"], {"first": [], "second": []})
            if g["date"] <= mid_date:
                player_games[g["player_name"]]["first"].append(pts)
            else:
                player_games[g["player_name"]]["second"].append(pts)
        best_delta = -999
        for pname, halves in player_games.items():
            if len(halves["first"]) >= 3 and len(halves["second"]) >= 3:
                delta = (sum(halves["second"])/len(halves["second"])) - \
                        (sum(halves["first"])/len(halves["first"]))
                if delta > best_delta:
                    best_delta = delta
                    most_improved_player = pname
                    most_improved_delta  = round(delta, 2)

    # Most consistent player
    player_all_games = {}
    for g in game_row:
        pts = calc_player_points(g["kills"], g["deaths"], g["assists"], g["cs"], g["win"])
        player_all_games.setdefault(g["player_name"], []).append(pts)
    consistent_player_name = None
    consistent_player_sd   = None
    eligible = [(p, stdev(pts)) for p, pts in player_all_games.items() if len(pts) >= 5]
    if eligible:
        cp, csd = min(eligible, key=lambda x: x[1])
        consistent_player_name = cp
        consistent_player_sd   = round(csd, 2)

    # ── Fun stats ─────────────────────────────────────────────────────────────
    conn = db.get_db()
    matchup_rows = conn.execute(
        "SELECT * FROM matchups WHERE status = 'completed'"
    ).fetchall()
    conn.close()

    closest_matchup  = None
    biggest_blowout  = None
    if matchup_rows:
        def margin(m): return abs((m["home_points"] or 0) - (m["away_points"] or 0))
        closest_matchup_row = min(matchup_rows, key=margin)
        biggest_matchup_row = max(matchup_rows, key=margin)
        closest_matchup = db.get_matchup_by_id(closest_matchup_row["id"])
        biggest_blowout = db.get_matchup_by_id(biggest_matchup_row["id"])

    conn = db.get_db()
    ws_rows = conn.execute("SELECT ws.*, ft.team_name FROM week_scores ws JOIN fantasy_teams ft ON ws.fantasy_team_id = ft.id").fetchall()
    conn.close()
    highest_week = max(ws_rows, key=lambda r: r["total_points"]) if ws_rows else None
    lowest_week  = min(ws_rows, key=lambda r: r["total_points"]) if ws_rows else None

    return render_template("recap.html",
        champ_row=champ_row,
        consistent_team_name=consistent_team_name, consistent_stdev=consistent_stdev,
        best_trade_team=best_trade_team, best_trade_gain=best_trade_gain,
        waiver_king_name=waiver_king_name, waiver_king_pts=waiver_king_pts,
        best_game_player=best_game_player, best_game_pts=best_game_pts, best_game_date=best_game_date,
        highest_overall_player=highest_overall_player, highest_overall_pts=highest_overall_pts,
        most_improved_player=most_improved_player, most_improved_delta=most_improved_delta,
        consistent_player_name=consistent_player_name, consistent_player_sd=consistent_player_sd,
        closest_matchup=closest_matchup, biggest_blowout=biggest_blowout,
        highest_week=highest_week, lowest_week=lowest_week,
    )


@app.route("/admin/generate-schedule", methods=["POST"])
@admin_required
def admin_generate_schedule():
    if db.has_schedule():
        flash("Schedule already exists. Reset it before generating a new one.")
        return redirect(url_for("admin"))
    raw_week = request.form.get("starting_week", "").strip()
    starting_week = int(raw_week) if raw_week else matchup_engine.get_current_week_number()
    count = matchup_engine.generate_schedule(starting_week)
    flash(f"Schedule generated — {count} matchups created starting week {starting_week}.")
    return redirect(url_for("schedule"))


@app.route("/admin/finalize-week", methods=["POST"])
@admin_required
def admin_finalize_week():
    week_num = int(request.form.get("week_number",
                                    matchup_engine.get_current_week_number()))
    count = matchup_engine.finalize_week(week_num)
    if count:
        flash(f"Finalised {count} matchup(s) for week {week_num}.")
    else:
        flash(f"No matchups to finalise for week {week_num} (already done or none scheduled).")
    return redirect(url_for("admin"))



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


@app.route("/admin/process-waivers", methods=["POST"])
@admin_required
def admin_process_waivers():
    force = request.form.get("force") == "1"
    # Lock-window claims land in queued_moves, not waiver_claims. Force-process
    # must materialise them first, otherwise process_waivers sees no claims and
    # clears the waiver with no winner.
    if force:
        move_queue.process_queued_moves(types={"waiver_claim", "waiver_claim_team"})
    claimed = waiver_wire.process_waivers(force=force)
    label = "Force-processed" if force else "Processed"
    if claimed:
        flash(f"{label} waivers — {claimed} claim(s) successful.")
    else:
        flash(f"{label} waivers — no claims awarded.")
    return redirect(request.referrer or url_for("admin"))


@app.route("/admin/init-waiver-priority", methods=["POST"])
@admin_required
def admin_init_waiver_priority():
    count = waiver_wire.init_waiver_priority()
    flash(f"Waiver priority initialised for {count} team(s) (worst standings = rank 1).")
    return redirect(url_for("admin"))


@app.route("/admin/trades/<int:trade_id>/force", methods=["POST"])
@admin_required
def admin_force_trade(trade_id):
    ok, err = trade_engine.admin_force_complete(trade_id)
    flash("Trade force-completed." if ok else err)
    return redirect(url_for("trade_detail", trade_id=trade_id))


@app.route("/admin/recalculate", methods=["POST"])
@admin_required
def admin_recalculate():
    target = date.fromisoformat(request.form["date"])
    count = recalculate_scores_for_date(target)
    if count:
        flash(f"Recalculated {count} score entries for {target}.")
    else:
        flash(f"No game results found for {target}.")
    return redirect(url_for("admin"))


@app.route("/admin/users", methods=["POST"])
@admin_required
def admin_create_user():
    username  = request.form["username"].strip()
    password  = request.form["password"]
    is_admin  = "is_admin" in request.form
    ft_id_raw = request.form.get("fantasy_team_id", "").strip()
    ft_id     = int(ft_id_raw) if ft_id_raw else None
    try:
        db.create_user(username, generate_password_hash(password), is_admin, ft_id)
        flash(f"User '{username}' created.")
    except Exception:
        flash(f"Username '{username}' already exists.")
    return redirect(url_for("admin"))


@app.route("/admin/users/<int:user_id>/assign-team", methods=["POST"])
@admin_required
def admin_assign_team(user_id):
    team_id = request.form.get("fantasy_team_id") or None
    if team_id:
        team_id = int(team_id)
    db.assign_user_team(user_id, team_id)
    flash("Team assignment updated.")
    return redirect(url_for("admin"))


@app.route("/admin/users/<int:user_id>/delete", methods=["POST"])
@admin_required
def admin_delete_user(user_id):
    if user_id == session.get("user_id"):
        flash("You cannot delete your own account.")
        return redirect(url_for("admin"))
    db.delete_user(user_id)
    flash("User deleted.")
    return redirect(url_for("admin"))


@app.route("/admin/settings", methods=["GET", "POST"])
@admin_required
def admin_settings():
    if request.method == "POST":
        for team in db.get_all_fantasy_teams():
            email = request.form.get(f"email_{team['id']}", "").strip()
            db.update_team_email(team["id"], email)
        flash("Email settings saved.")
        return redirect(url_for("admin_settings"))
    teams = db.get_all_fantasy_teams()
    return render_template("admin_settings.html", teams=teams)


if __name__ == "__main__":
    app.run(debug=True)
