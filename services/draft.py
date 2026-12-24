"""
draft.py — Snake draft state management.

State is persisted to draft_state.json in the project directory.

Free-pick snake order (7 rounds × N teams):
  Each round the pick order reverses (snake).
  Teams may pick any available player or pro team when it's their turn,
  as long as they still have an empty slot to fill.
"""

import json
import os
import random
from datetime import datetime, timezone


def _now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _state_path():
    """Full path of draft_state.json. Read on each call so tests can change DATA_DIR."""
    data_dir = os.environ.get("DATA_DIR") or os.path.dirname(__file__)
    return os.path.join(data_dir, "draft_state.json")


SLOTS = ["Top", "Jungle", "Mid", "ADC", "Support", "Flex", "Team"]
NUM_TEAMS = 6        # default — overridden by actual team count at runtime
TOTAL_PICKS = NUM_TEAMS * len(SLOTS)  # 42 — kept for reference only


def _n(team_order):
    """Number of teams in this draft."""
    return len(team_order)


def _total(team_order):
    """Total picks for this draft."""
    return len(team_order) * len(SLOTS)


# ── State I/O ─────────────────────────────────────────────────────────────────

def load_state():
    """Returns the draft state dict, or None if no draft has been initialised."""
    if not os.path.exists(_state_path()):
        return None
    with open(_state_path()) as f:
        return json.load(f)


def save_state(state):
    with open(_state_path(), "w") as f:
        json.dump(state, f, indent=2)


def init_state(team_order, randomize=False, pick_timer_seconds=None):
    """
    Initialise a fresh draft.
    team_order         : list of fantasy_team ids in draft order.
    randomize          : if True, shuffle the order before saving.
    pick_timer_seconds : seconds per pick (None = no timer).
    """
    order = [int(t) for t in team_order]
    if randomize:
        random.shuffle(order)
    state = {
        "started": True,
        "complete": False,
        "paused": False,
        "current_pick": 0,
        "team_order": order,
        "pick_timer_seconds": pick_timer_seconds,
        "pick_started_at": _now_iso(),
        "picks": [],
    }
    save_state(state)
    return state


def reset_state():
    if os.path.exists(_state_path()):
        os.remove(_state_path())


# ── Pick logic ────────────────────────────────────────────────────────────────

def pick_to_team(pick_number, team_order):
    """Returns team_id for a given 0-indexed pick number (snake order)."""
    n         = _n(team_order)
    round_num = pick_number // n
    pos       = pick_number % n
    if round_num % 2 == 0:          # forward
        return team_order[pos]
    else:                           # backward
        return team_order[n - 1 - pos]


def current_pick_info(state):
    """Returns (pick_number, team_id) for the current pick."""
    pick    = state["current_pick"]
    team_id = pick_to_team(pick, state["team_order"])
    return pick, team_id


def record_pick(state, team_id, player_or_team, slot):
    """Append a pick record to state["picks"] and save."""
    state.setdefault("picks", []).append({
        "pick_num": state["current_pick"],
        "team_id":  team_id,
        "player":   player_or_team,
        "slot":     slot,
    })
    save_state(state)


def advance(state):
    """Increment pick counter, mark complete if finished, and save."""
    state["current_pick"] += 1
    state["pick_started_at"] = _now_iso()
    if state["current_pick"] >= _total(state["team_order"]):
        state["complete"] = True
    save_state(state)


def full_order(state):
    """Returns list of (pick_number, team_id) for all picks (no slot — free pick)."""
    return [
        (i, pick_to_team(i, state["team_order"]))
        for i in range(_total(state["team_order"]))
    ]
