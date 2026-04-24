"""Waiver wire: drop, claim, pickup, and queued-move cancellation."""

from flask import (
    Blueprint, render_template, request, redirect, url_for, flash,
)

import database as db
from integrations import lolesports_schedule as lolesports_mod
from services import queued_moves as move_queue
from services import waivers as waiver_wire
from auth import login_required, get_current_user, is_team_owner
from helpers import _week_range, is_roster_locked
from .common import _player_projection


waivers_bp = Blueprint("waivers", __name__)


@waivers_bp.route("/waivers")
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

    my_slot_map  = db.get_roster_player_slots(my_team_id) if my_team_id else {}
    my_team_pick = db.get_roster_team_slot(my_team_id) if my_team_id else None
    roster_full  = sum(1 for pid in my_slot_map.values() if pid is not None) >= 6

    all_form      = db.get_all_player_form()
    roster_locked = is_roster_locked()
    my_queued = db.get_queued_moves_for_team(my_team_id) if my_team_id else []
    all_queued = db.get_all_pending_queued_moves() if (user and user["is_admin"]) else []

    available_info = {}
    for p in free_agents:
        available_info[p["player_name"]] = {"role": p["role"], "on_waiver": False}
    for w in active_waivers:
        if w["player_name"]:
            available_info[w["player_name"]] = {"role": w["role"], "on_waiver": True}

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

    COMPAT = waiver_wire.COMPATIBLE_SLOTS
    roster_upgrades = []
    if my_team_id:
        for row in my_roster:
            if row["slot"] == "Team" or not row["player_name"]:
                continue
            my_form = all_form.get(row["player_name"])
            my_l3   = float(my_form["last_3_avg"] or 0) if my_form else 0
            my_avg  = float(my_form["season_avg"] or 0) if my_form else 0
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


@waivers_bp.route("/waivers/drop", methods=["POST"])
@login_required
def waiver_drop():
    user = get_current_user()
    if not user or (not user["fantasy_team_id"] and not user["is_admin"]):
        flash("You don't have a fantasy team.")
        return redirect(url_for("waivers.waiver_wire_page"))
    drop_type = request.form.get("drop_type", "player")

    if user["is_admin"]:
        raw_tid = request.form.get("team_id", "").strip()
        target_team_id = int(raw_tid) if raw_tid else user["fantasy_team_id"]
        if not target_team_id:
            flash("Specify which team's player to drop.")
            return redirect(url_for("waivers.waiver_wire_page"))
    else:
        target_team_id = user["fantasy_team_id"]
        if not is_team_owner(target_team_id):
            flash("You can only drop players from your own team.")
            return redirect(url_for("waivers.waiver_wire_page"))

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
        return redirect(url_for("waivers.waiver_wire_page"))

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
    return redirect(request.referrer or url_for("waivers.waiver_wire_page"))


@waivers_bp.route("/waivers/claim", methods=["POST"])
@login_required
def waiver_claim():
    user = get_current_user()
    if not user or not user["fantasy_team_id"]:
        flash("You don't have a fantasy team.")
        return redirect(url_for("waivers.waiver_wire_page"))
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
        return redirect(url_for("waivers.waiver_wire_page"))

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
    return redirect(url_for("waivers.waiver_wire_page"))


@waivers_bp.route("/waivers/pickup", methods=["POST"])
@login_required
def waiver_pickup():
    user = get_current_user()
    if not user or not user["fantasy_team_id"]:
        flash("You don't have a fantasy team.")
        return redirect(url_for("waivers.waiver_wire_page"))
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
        return redirect(url_for("waivers.waiver_wire_page"))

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
    return redirect(url_for("waivers.waiver_wire_page"))


@waivers_bp.route("/waivers/cancel-claim", methods=["POST"])
@login_required
def waiver_cancel_claim():
    user = get_current_user()
    if not user or not user["fantasy_team_id"]:
        flash("You don't have a fantasy team.")
        return redirect(url_for("waivers.waiver_wire_page"))

    claim_id = int(request.form.get("claim_id", 0))
    ok, err  = waiver_wire.cancel_claim(claim_id, user["fantasy_team_id"])
    flash("Claim cancelled." if ok else err)
    return redirect(url_for("waivers.waiver_wire_page"))


@waivers_bp.route("/waivers/cancel-queued", methods=["POST"])
@login_required
def cancel_queued_move():
    user = get_current_user()
    if not user:
        return redirect(url_for("waivers.waiver_wire_page"))
    move_id = int(request.form.get("move_id", 0))
    team_id = None if user["is_admin"] else user["fantasy_team_id"]
    ok = db.cancel_queued_move(move_id, team_id)
    flash("Queued move cancelled." if ok else "Could not cancel — move not found or already processed.")
    return redirect(url_for("waivers.waiver_wire_page"))
