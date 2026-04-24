"""Draft flow: setup, pick form, snake picks, queue, autopick, reset, recap."""

from datetime import datetime, timezone

from flask import (
    Blueprint, render_template, request, redirect, url_for, flash,
)

import database as db
from services import draft as draft_manager
from auth import login_required, admin_required, get_current_user, is_team_owner


draft_bp = Blueprint("draft", __name__)


@draft_bp.route("/draft/setup", methods=["GET"])
@login_required
def draft_setup():
    teams     = db.get_all_fantasy_teams()
    state     = draft_manager.load_state()
    num_teams = int(request.args.get("n", max(len(teams), 4)))
    num_teams = max(4, min(10, num_teams))
    return render_template("draft_setup.html", teams=teams, state=state,
                           num_teams=num_teams)


@draft_bp.route("/draft/setup", methods=["POST"])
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
            return redirect(url_for("draft.draft_setup"))
        try:
            db.create_fantasy_team(owner_name=owner, team_name=team_name)
        except Exception:
            pass
        ft = db.get_fantasy_team_by_name(team_name)
        if not ft:
            flash(f"Could not create team '{team_name}'.")
            return redirect(url_for("draft.draft_setup"))
        team_ids.append(ft["id"])

    randomize  = "randomize" in request.form
    num_teams  = int(request.form.get("num_teams", len(team_ids)))
    raw_timer  = request.form.get("pick_timer", "").strip()
    pick_timer = int(raw_timer) if raw_timer else None
    draft_manager.init_state(team_ids[:num_teams], randomize=randomize,
                             pick_timer_seconds=pick_timer)
    db.clear_draft_picks()
    flash("Draft initialised — good luck!")
    return redirect(url_for("draft.draft"))


@draft_bp.route("/draft")
@login_required
def draft():
    state = draft_manager.load_state()
    if not state:
        return redirect(url_for("draft.draft_setup"))

    fantasy_teams = {ft["id"]: ft for ft in db.get_all_fantasy_teams()}

    def build_full_roster(team_id):
        picked = {row["slot"]: row for row in db.get_roster(team_id)}
        return [picked.get(s) for s in draft_manager.SLOTS]

    rosters = {tid: build_full_roster(tid) for tid in state["team_order"]}

    if state["complete"]:
        player_images = {p["player_name"]: p["image_url"] for p in db.get_all_players()}
        pick_numbers = {(p["team_id"], p["player"]): p["pick_num"] + 1
                        for p in state.get("picks", [])}
        return render_template("draft.html", state=state, complete=True,
                               fantasy_teams=fantasy_teams, rosters=rosters,
                               slots=draft_manager.SLOTS,
                               player_images=player_images,
                               pick_numbers=pick_numbers)

    pick_num, current_team_id = draft_manager.current_pick_info(state)

    # Self-heal: advance past any team whose slots are all filled.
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

    can_pick = is_team_owner(current_team_id)

    drafted_player_ids = set(db.get_all_drafted_player_ids())
    drafted_team_names = set(db.get_drafted_team_picks())
    filled_slots       = db.get_team_filled_slots(current_team_id)
    role_filter        = request.args.get("role", "")

    def can_place(role):
        return role not in filled_slots or "Flex" not in filled_slots

    if role_filter:
        pool = db.get_players_by_role(role_filter)
    else:
        pool = db.get_all_players()
    available_players = [p for p in pool
                         if p["id"] not in drafted_player_ids and can_place(p["role"])]

    available_teams = (
        [t for t in db.get_pro_team_names() if t not in drafted_team_names]
        if "Team" not in filled_slots else []
    )

    upcoming = draft_manager.full_order(state)[pick_num: pick_num + 8]

    player_stats = {row["id"]: row for row in db.get_players_with_stats()}
    team_stats   = db.get_pro_team_stats()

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


@draft_bp.route("/draft/pick", methods=["POST"])
@login_required
def draft_pick():
    state = draft_manager.load_state()
    if not state or state["complete"]:
        flash("Draft is not active.")
        return redirect(url_for("draft.draft"))
    if state.get("paused"):
        flash("Draft is paused.")
        return redirect(url_for("draft.draft"))

    pick_num, current_team_id = draft_manager.current_pick_info(state)

    if not is_team_owner(current_team_id):
        flash("It's not your turn!")
        return redirect(url_for("draft.draft"))

    submitted_team_id = int(request.form.get("fantasy_team_id", 0))
    if submitted_team_id != current_team_id:
        flash("Team mismatch — please refresh and try again.")
        return redirect(url_for("draft.draft"))

    team_pick = request.form.get("team_pick", "").strip()
    if team_pick:
        filled = db.get_team_filled_slots(current_team_id)
        if "Team" in filled:
            flash("Your Team slot is already filled.")
            return redirect(url_for("draft.draft"))
        if team_pick in db.get_drafted_team_picks():
            flash(f"{team_pick} is already drafted.")
            return redirect(url_for("draft.draft"))
        db.set_draft_pick(current_team_id, "Team", player_id=None, team_pick=team_pick)
        db.remove_team_from_all_queues(team_pick)
        draft_manager.record_pick(state, current_team_id, team_pick, "Team")
    else:
        raw = request.form.get("player_id", "").strip()
        if not raw:
            flash("Select a player or pro team.")
            return redirect(url_for("draft.draft"))
        player_id = int(raw)
        if player_id in db.get_all_drafted_player_ids():
            flash("That player is already drafted.")
            return redirect(url_for("draft.draft"))
        player = db.get_player_by_id(player_id)
        slot   = db.find_slot_for_player(current_team_id, player["role"])
        if not slot:
            flash(f"No open slot for {player['player_name']} ({player['role']}) — "
                  f"your {player['role']} and Flex slots are both filled.")
            return redirect(url_for("draft.draft"))
        db.set_draft_pick(current_team_id, slot, player_id=player_id)
        db.remove_from_all_queues(player_id)
        draft_manager.record_pick(state, current_team_id, player["player_name"], slot)

    draft_manager.advance(state)
    return redirect(url_for("draft.draft"))


@draft_bp.route("/draft/reset", methods=["POST"])
@admin_required
def draft_reset():
    draft_manager.reset_state()
    db.clear_draft_picks()
    flash("Draft reset.")
    return redirect(url_for("draft.draft_setup"))


@draft_bp.route("/draft/full-reset", methods=["POST"])
@admin_required
def draft_full_reset():
    """Reset draft state and all picks, but keep fantasy teams intact."""
    draft_manager.reset_state()
    db.clear_draft_picks()
    db.clear_all_draft_queues()
    flash("Draft fully reset — teams are intact, picks and queue cleared.")
    return redirect(url_for("draft.draft_setup"))


@draft_bp.route("/draft/pause", methods=["POST"])
@admin_required
def draft_pause():
    state = draft_manager.load_state()
    if state and not state.get("complete"):
        state["paused"] = True
        state["pick_started_at"] = None
        draft_manager.save_state(state)
        flash("Draft paused.")
    return redirect(url_for("draft.draft"))


@draft_bp.route("/draft/resume", methods=["POST"])
@admin_required
def draft_resume():
    state = draft_manager.load_state()
    if state and not state.get("complete"):
        state["paused"] = False
        state["pick_started_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        draft_manager.save_state(state)
        flash("Draft resumed.")
    return redirect(url_for("draft.draft"))


@draft_bp.route("/draft/queue", methods=["GET"])
@login_required
def draft_queue_page():
    user = get_current_user()
    team_id = user.get("fantasy_team_id")
    if not team_id:
        flash("You don't have a fantasy team assigned yet.")
        return redirect(url_for("views.standings"))

    state       = draft_manager.load_state()
    draft_live  = state and not state.get("complete")

    queue             = db.get_draft_queue(team_id)
    queued_player_ids = {row["player_id"] for row in queue if row["player_id"]}
    queued_team_names = {row["team_pick"] for row in queue if row["team_pick"]}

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


@draft_bp.route("/draft/queue/save", methods=["POST"])
@login_required
def draft_queue_save():
    user    = get_current_user()
    team_id = user.get("fantasy_team_id")
    if not team_id:
        flash("No team assigned.")
        return redirect(url_for("draft.draft"))

    queue_items = request.form.getlist("queue_items")
    db.set_draft_queue(team_id, queue_items)
    flash("Queue saved.")
    return redirect(url_for("draft.draft_queue_page"))


@draft_bp.route("/draft/autopick", methods=["POST"])
@login_required
def draft_autopick():
    """Autopick — triggered by JS timer expiry or the 'Autopick' button."""
    state = draft_manager.load_state()
    if not state or state["complete"]:
        return redirect(url_for("draft.draft"))
    if state.get("paused"):
        return redirect(url_for("draft.draft"))

    pick_num, current_team_id = draft_manager.current_pick_info(state)

    timer_secs      = state.get("pick_timer_seconds")
    pick_started_at = state.get("pick_started_at")
    timer_expired   = False
    if timer_secs and pick_started_at:
        started  = datetime.fromisoformat(pick_started_at)
        elapsed  = (datetime.now(timezone.utc) - started).total_seconds()
        timer_expired = elapsed >= timer_secs

    if not (is_team_owner(current_team_id) or timer_expired):
        flash("It's not your turn.")
        return redirect(url_for("draft.draft"))

    drafted_ids   = set(db.get_all_drafted_player_ids())
    drafted_teams = set(db.get_drafted_team_picks())
    pick          = db.get_best_autopick(current_team_id, drafted_ids, drafted_teams)

    if not pick:
        flash("No available players to autopick.")
        return redirect(url_for("draft.draft"))

    if pick["type"] == "team":
        db.set_draft_pick(current_team_id, "Team",
                          player_id=None, team_pick=pick["team_pick"])
        db.remove_team_from_all_queues(pick["team_pick"])
        draft_manager.record_pick(state, current_team_id, pick["team_pick"], "Team")
    else:
        player = db.get_player_by_id(pick["player_id"])
        if not player:
            flash("Autopick failed — player not found.")
            return redirect(url_for("draft.draft"))
        slot = db.find_slot_for_player(current_team_id, player["role"])
        if not slot:
            flash("Autopick failed — no valid slot.")
            return redirect(url_for("draft.draft"))
        db.set_draft_pick(current_team_id, slot, player_id=pick["player_id"])
        db.remove_from_all_queues(pick["player_id"])
        draft_manager.record_pick(state, current_team_id, player["player_name"], slot)

    draft_manager.advance(state)
    return redirect(url_for("draft.draft"))


@draft_bp.route("/draft/recap")
@login_required
def draft_recap():
    state = draft_manager.load_state()
    if not state:
        flash("Draft has not taken place yet.")
        return redirect(url_for("views.standings"))

    fantasy_teams = {ft["id"]: ft for ft in db.get_all_fantasy_teams()}
    n_teams       = len(state.get("team_order", [1]))
    pick_records  = state.get("picks", [])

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
            "team":       fantasy_teams.get(team_id),
            "slot":       slot,
            "player":     player_name,
            "role":       role,
            "season_pts": season_pts,
        })
    conn.close()

    if not picks:
        flash("No picks recorded yet.")
        return redirect(url_for("views.standings"))

    all_pts    = [p["season_pts"] for p in picks if p["slot"] != "Team"]
    max_pts    = max(all_pts) if all_pts else 0
    min_pts    = min(all_pts) if all_pts else 0
    median_pts = sorted(all_pts)[len(all_pts)//2] if all_pts else 0

    def value_score(p):
        if p["slot"] == "Team":
            return -999
        return p["season_pts"] - (median_pts * (1 - (p["pick_num"] / len(picks)) * 0.5))
    best_pick = max(picks, key=value_score) if picks else None

    reach_candidates = [p for p in picks if p["slot"] != "Team" and p["season_pts"] < median_pts]
    biggest_reach = min(reach_candidates, key=lambda p: p["pick_num"]) if reach_candidates else None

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
