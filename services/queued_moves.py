"""
queued_moves.py — Lock-window move queue.

During the roster lock window (Tue 22:00 UTC → Sun 22:00 UTC), drops/claims/pickups
are stored here instead of executing immediately. At Sunday 22:00 UTC (roster
unlock) the scheduler calls process_queued_moves() which executes all pending
entries in submission order, so queued waiver_claims land in waiver_claims
before the next midnight process_waivers pass.
"""

import json
import logging
from datetime import datetime, timezone

import database as db
from services import waivers as waiver_wire

logger = logging.getLogger(__name__)

_MOVE_LABELS = {
    "drop":               "Drop player",
    "drop_team":          "Drop team pick",
    "waiver_claim":       "Waiver claim",
    "waiver_claim_team":  "Waiver claim (team)",
    "pickup":             "Free-agent pickup",
    "pickup_team":        "Free-agent pickup (team)",
}


def queue_move(move_type, fantasy_team_id, user_id, payload: dict) -> int:
    """Serialise and store a pending move.  Returns the new row id."""
    now = datetime.now(timezone.utc).isoformat()
    return db.insert_queued_move(
        move_type, fantasy_team_id, user_id, json.dumps(payload), now
    )


def label_for(move_type: str) -> str:
    return _MOVE_LABELS.get(move_type, move_type.replace("_", " ").title())


def describe_move(move) -> str:
    """Human-readable summary of a queued move row."""
    payload = json.loads(move["payload"])
    t = move["move_type"]
    if t == "drop":
        p = db.get_player_by_id(payload["player_id"])
        name = p["player_name"] if p else f"player #{payload['player_id']}"
        return f"Drop {name}"
    if t == "drop_team":
        return f"Drop team pick: {payload.get('team_pick', '?')}"
    if t == "waiver_claim":
        p = db.get_player_by_id(payload["player_id"])
        name = p["player_name"] if p else f"player #{payload['player_id']}"
        drop_note = ""
        if payload.get("drop_player_id"):
            dp = db.get_player_by_id(payload["drop_player_id"])
            drop_name = dp["player_name"] if dp else f"player #{payload['drop_player_id']}"
            drop_note = f", drop {drop_name}"
        return f"Claim {name} ({payload.get('target_slot', '?')}){drop_note}"
    if t == "waiver_claim_team":
        drop_note = f", drop {payload['drop_team_pick']}" if payload.get("drop_team_pick") else ""
        return f"Claim team {payload.get('team_pick', '?')}{drop_note}"
    if t == "pickup":
        p = db.get_player_by_id(payload["player_id"])
        name = p["player_name"] if p else f"player #{payload['player_id']}"
        drop_note = ""
        if payload.get("drop_player_id"):
            dp = db.get_player_by_id(payload["drop_player_id"])
            drop_name = dp["player_name"] if dp else f"player #{payload['drop_player_id']}"
            drop_note = f", drop {drop_name}"
        return f"Pick up {name} ({payload.get('target_slot', '?')}){drop_note}"
    if t == "pickup_team":
        drop_note = f", drop existing" if payload.get("drop_existing") else ""
        return f"Pick up team {payload.get('team_pick', '?')}{drop_note}"
    return label_for(t)


def process_queued_moves(types=None) -> int:
    """
    Execute all pending queued moves in submission order.
    Called by the scheduler at Sunday 22:00 UTC (roster unlock) — also by the
    admin force-process flow to drain queued waiver_claims before the next
    midnight process_waivers pass.

    types: optional iterable of move_type strings — when set, only moves of
    those types are executed (admin force-process uses this to drain queued
    waiver claims before running waiver resolution, without triggering
    unrelated lock-window moves like drops or free-agent pickups).

    Returns the number of successfully executed moves.
    """
    allowed = set(types) if types is not None else None
    moves = db.get_all_pending_queued_moves()
    executed = 0
    now = datetime.now(timezone.utc).isoformat()

    for move in moves:
        move_id = move["id"]
        team_id = move["fantasy_team_id"]
        payload = json.loads(move["payload"])
        t = move["move_type"]

        if allowed is not None and t not in allowed:
            continue

        try:
            ok, note = _execute(t, team_id, payload)
            status = "executed" if ok else "failed"
            db.resolve_queued_move(move_id, status, now, note or "")
            if ok:
                executed += 1
                logger.info("Queued move #%d (%s) executed for team %d.", move_id, t, team_id)
            else:
                logger.warning("Queued move #%d (%s) failed: %s", move_id, t, note)
        except Exception as exc:
            db.resolve_queued_move(move_id, "failed", now, str(exc))
            logger.exception("Queued move #%d (%s) raised an exception.", move_id, t)

    return executed


def _execute(move_type, team_id, payload):
    if move_type == "drop":
        return waiver_wire.drop_player(team_id, payload["player_id"])
    if move_type == "drop_team":
        return waiver_wire.drop_team_pick(team_id)
    if move_type == "waiver_claim":
        return waiver_wire.claim_waiver_player(
            payload["player_id"],
            team_id,
            payload.get("target_slot", ""),
            payload.get("drop_player_id"),
        )
    if move_type == "waiver_claim_team":
        return waiver_wire.claim_waiver_team_pick(
            payload["team_pick"],
            team_id,
            payload.get("drop_team_pick"),
        )
    if move_type == "pickup":
        return waiver_wire.pickup_free_agent(
            payload["player_id"],
            team_id,
            payload.get("target_slot", ""),
            payload.get("drop_player_id"),
        )
    if move_type == "pickup_team":
        return waiver_wire.pickup_free_team(
            payload["team_pick"],
            team_id,
            bool(payload.get("drop_existing")),
        )
    return False, f"Unknown move type: {move_type}"
