"""
trades.py — Trade system logic.

Flow:
  offer_trade()        → status='pending'
  respond_to_trade()   → status='accepted' or 'rejected'
  cast_veto_vote()     → if 3+ vetoes → status='vetoed'
  process_accepted_trades() (scheduler daily) → status='completed', rosters swapped
"""

from datetime import datetime, timedelta, timezone

import database as db
import notifications as notif

PLAYER_SLOTS   = ["Top", "Jungle", "Mid", "ADC", "Support", "Flex"]
VETO_THRESHOLD = 3   # votes needed to block a trade (out of 4 eligible teams)
VETO_HOURS     = 24  # hours the veto window stays open after acceptance


def _now():
    return datetime.now(timezone.utc)


# ── Offer ─────────────────────────────────────────────────────────────────────

def offer_trade(offering_team_id, receiving_team_id, offered_ids, requested_ids,
                offered_team_pick=None, requested_team_pick=None):
    """
    Submit a trade offer.
    offered_ids        — player_ids the offering team is giving up
    requested_ids      — player_ids the offering team wants from the other team
    offered_team_pick  — pro team name being offered (optional)
    requested_team_pick — pro team name being requested (optional)
    Returns (success, error_msg).
    """
    if not offered_ids and not offered_team_pick:
        return False, "Must include at least one player or team pick on each side."
    if not requested_ids and not requested_team_pick:
        return False, "Must include at least one player or team pick on each side."
    if offering_team_id == receiving_team_id:
        return False, "Cannot trade with yourself."

    # Verify all offered players are on the offering team
    offering_roster = {r["player_id"] for r in db.get_players_on_roster(offering_team_id)}
    for pid in offered_ids:
        if pid not in offering_roster:
            return False, "One or more offered players are not on your roster."

    # Verify all requested players are on the receiving team
    receiving_roster = {r["player_id"] for r in db.get_players_on_roster(receiving_team_id)}
    for pid in requested_ids:
        if pid not in receiving_roster:
            return False, "One or more requested players are not on the other team's roster."

    # Verify team picks belong to the correct teams
    if offered_team_pick:
        if db.get_roster_team_slot(offering_team_id) != offered_team_pick:
            return False, f"Your Team slot does not have {offered_team_pick}."
    if requested_team_pick:
        if db.get_roster_team_slot(receiving_team_id) != requested_team_pick:
            return False, f"The other team's Team slot does not have {requested_team_pick}."

    now = _now().isoformat()
    trade_id = db.insert_trade(offering_team_id, receiving_team_id, now)
    for pid in offered_ids:
        db.insert_trade_player(trade_id, pid, "offered")
    for pid in requested_ids:
        db.insert_trade_player(trade_id, pid, "requested")
    if offered_team_pick:
        db.insert_trade_player(trade_id, None, "offered", team_pick=offered_team_pick)
    if requested_team_pick:
        db.insert_trade_player(trade_id, None, "requested", team_pick=requested_team_pick)

    # Notify receiving team
    offering_team = db.get_fantasy_team(offering_team_id)
    player_names  = [db.get_player_by_id(pid)["player_name"] for pid in offered_ids]
    if offered_team_pick:
        player_names.append(offered_team_pick)
    wanted_names  = [db.get_player_by_id(pid)["player_name"] for pid in requested_ids]
    if requested_team_pick:
        wanted_names.append(requested_team_pick)
    msg = (
        f"New trade offer from {offering_team['team_name']}: "
        f"they offer {', '.join(player_names)} for "
        f"your {', '.join(wanted_names)}."
    )
    notif.notify_team(receiving_team_id,
                      f"New trade offer from {offering_team['team_name']}", msg)
    return True, None


# ── Respond ───────────────────────────────────────────────────────────────────

def respond_to_trade(trade_id, responding_team_id, accept):
    """
    Accept or reject a pending trade. Only the receiving team may respond.
    Returns (success, error_msg).
    """
    trade = db.get_trade_by_id(trade_id)
    if not trade:
        return False, "Trade not found."
    if trade["status"] != "pending":
        return False, "Trade is no longer pending."
    if trade["receiving_team_id"] != responding_team_id:
        return False, "Only the receiving team can respond to this trade."

    now = _now().isoformat()

    if not accept:
        db.update_trade_status(trade_id, "rejected", now)
        offering_team = db.get_fantasy_team(trade["offering_team_id"])
        msg = f"Your trade offer to {trade['receiving_team_name']} was rejected."
        notif.notify_team(trade["offering_team_id"],
                          f"Trade rejected by {trade['receiving_team_name']}", msg)
        return True, None

    # Validate slot rules before accepting
    ok, err = _validate_trade_slots(trade_id)
    if not ok:
        return False, f"Trade cannot be accepted — {err}"

    db.update_trade_status(trade_id, "accepted", now)

    offering_team = db.get_fantasy_team(trade["offering_team_id"])
    msg = (f"Your trade offer was accepted by {trade['receiving_team_name']}! "
           f"It enters a {VETO_HOURS}-hour veto window.")
    notif.notify_team(trade["offering_team_id"],
                      f"Trade accepted by {trade['receiving_team_name']}", msg)
    return True, None


# ── Veto ──────────────────────────────────────────────────────────────────────

def cast_veto_vote(trade_id, voting_team_id, vote):
    """
    Cast a veto or approve vote on an accepted trade.
    Any team except the two involved may vote.
    Returns (success, error_msg).
    """
    trade = db.get_trade_by_id(trade_id)
    if not trade:
        return False, "Trade not found."
    if trade["status"] != "accepted":
        return False, "Trade is not in the veto window."
    if voting_team_id in (trade["offering_team_id"], trade["receiving_team_id"]):
        return False, "The teams involved cannot vote on their own trade."
    if db.has_voted(trade_id, voting_team_id):
        return False, "Your team has already voted on this trade."
    if vote not in ("veto", "approve"):
        return False, "Vote must be 'veto' or 'approve'."

    db.insert_trade_vote(trade_id, voting_team_id, vote)

    # Check if veto threshold is reached
    votes = db.get_trade_votes(trade_id)
    veto_count = sum(1 for v in votes if v["vote"] == "veto")
    if veto_count >= VETO_THRESHOLD:
        now = _now().isoformat()
        db.update_trade_status(trade_id, "vetoed", now)
        msg = (f"Trade between {trade['offering_team_name']} and "
               f"{trade['receiving_team_name']} was vetoed by the league "
               f"({veto_count} veto votes).")
        notif.notify_team(trade["offering_team_id"],  "Trade vetoed", msg)
        notif.notify_team(trade["receiving_team_id"], "Trade vetoed", msg)

    return True, None


# ── Slot validation ───────────────────────────────────────────────────────────

def _validate_trade_slots(trade_id):
    """
    Simulate both rosters post-trade. Returns (True, None) if valid,
    or (False, error_string) if a player can't be placed.
    """
    trade   = db.get_trade_by_id(trade_id)
    players = db.get_trade_players(trade_id)

    offered   = [p for p in players if p["direction"] == "offered"]   # leaving offering team
    requested = [p for p in players if p["direction"] == "requested"]  # leaving receiving team

    ok_a, err_a = _check_roster_after_trade(
        trade["offering_team_id"], offered, requested
    )
    if not ok_a:
        return False, err_a

    ok_b, err_b = _check_roster_after_trade(
        trade["receiving_team_id"], requested, offered
    )
    if not ok_b:
        return False, err_b

    return True, None


def _check_roster_after_trade(team_id, leaving_players, arriving_players):
    """
    Simulate removing `leaving_players` and adding `arriving_players` to team_id.
    Uses greedy slot assignment: role slot first, then Flex.
    Returns (True, None) or (False, error).
    """
    slot_map = db.get_roster_player_slots(team_id)  # {slot: player_id}
    slot_map["Team"] = db.get_roster_team_slot(team_id)  # add Team slot

    # Remove leaving items
    leaving_ids = {p["player_id"] for p in leaving_players if not p.get("team_pick")}
    leaving_teams = {p["team_pick"] for p in leaving_players if p.get("team_pick")}
    for slot, pid in list(slot_map.items()):
        if slot == "Team":
            if slot_map["Team"] in leaving_teams:
                slot_map["Team"] = None
        elif pid in leaving_ids:
            slot_map[slot] = None

    # Assign arriving items greedily
    for p in arriving_players:
        if p.get("team_pick"):
            # Team pick always goes to Team slot
            if slot_map.get("Team") is not None:
                return False, (f"Cannot receive {p['team_pick']} — "
                               f"Team slot is occupied after trade.")
            slot_map["Team"] = p["team_pick"]
        else:
            role = p["role"]
            placed = False
            # Try role-specific slot first
            if slot_map.get(role) is None:
                slot_map[role] = p["player_id"]
                placed = True
            # Try Flex slot
            elif slot_map.get("Flex") is None:
                slot_map["Flex"] = p["player_id"]
                placed = True
            if not placed:
                return False, (f"No valid slot for {p['display_name']} ({role}) — "
                               f"both {role} and Flex are occupied after trade.")

    return True, None


# ── Process (scheduler) ───────────────────────────────────────────────────────

def process_accepted_trades():
    """
    Complete trades that have passed the 24-hour veto window.
    Called by the daily scheduler job.
    Returns count of completed trades.
    """
    pending = db.get_accepted_trades_past_veto_window()
    completed = 0
    for trade in pending:
        ok, err = _validate_trade_slots(trade["id"])
        if not ok:
            # Roster changed since acceptance — cancel
            db.update_trade_status(trade["id"], "rejected", _now().isoformat())
            continue
        _execute_trade(trade["id"])
        db.update_trade_status(trade["id"], "completed", _now().isoformat())
        completed += 1

        msg = (f"Trade completed! {trade['offering_team_name']} and "
               f"{trade['receiving_team_name']} have swapped players.")
        notif.notify_team(trade["offering_team_id"],  "Trade completed", msg)
        notif.notify_team(trade["receiving_team_id"], "Trade completed", msg)

    return completed


def admin_force_complete(trade_id):
    """
    Admin override: immediately complete a pending or accepted trade,
    bypassing the veto window and slot validation.
    Returns (success, error_msg).
    """
    trade = db.get_trade_by_id(trade_id)
    if not trade:
        return False, "Trade not found."
    if trade["status"] not in ("pending", "accepted"):
        return False, f"Trade cannot be forced — status is '{trade['status']}'."

    _execute_trade(trade_id)
    now = _now().isoformat()
    db.update_trade_status(trade_id, "completed", now)

    msg = (f"Trade between {trade['offering_team_name']} and "
           f"{trade['receiving_team_name']} was completed by admin override.")
    notif.notify_team(trade["offering_team_id"],  "Trade completed (admin)", msg)
    notif.notify_team(trade["receiving_team_id"], "Trade completed (admin)", msg)
    return True, None


def _execute_trade(trade_id):
    """Swap players between rosters using greedy slot assignment."""
    trade   = db.get_trade_by_id(trade_id)
    players = db.get_trade_players(trade_id)
    offered   = [p for p in players if p["direction"] == "offered"]
    requested = [p for p in players if p["direction"] == "requested"]

    _apply_roster_swap(trade["offering_team_id"],  offered, requested)
    _apply_roster_swap(trade["receiving_team_id"], requested, offered)


def _apply_roster_swap(team_id, leaving_players, arriving_players):
    """Remove leaving players/teams, assign arriving items to best available slots."""
    slot_map = db.get_roster_player_slots(team_id)

    leaving_ids   = {p["player_id"] for p in leaving_players if not p.get("team_pick")}
    leaving_teams = {p["team_pick"]  for p in leaving_players if p.get("team_pick")}

    for slot, pid in list(slot_map.items()):
        if pid in leaving_ids:
            db.null_roster_slot(team_id, slot)
            slot_map[slot] = None
    if leaving_teams:
        db.null_roster_slot(team_id, "Team")

    for p in arriving_players:
        if p.get("team_pick"):
            db.set_roster_slot_team_pick(team_id, p["team_pick"])
        else:
            role = p["role"]
            if slot_map.get(role) is None:
                db.set_roster_slot_player(team_id, role, p["player_id"])
                slot_map[role] = p["player_id"]
            elif slot_map.get("Flex") is None:
                db.set_roster_slot_player(team_id, "Flex", p["player_id"])
                slot_map["Flex"] = p["player_id"]
