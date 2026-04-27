"""
waivers.py — Waiver wire processing logic.

Rules:
- Dropped players enter a 24-hour waiver period.
- Teams submit claims during the waiver period.
- At midnight UTC, claims for expired waivers are processed by priority order.
- Worst standings (fewest fantasy points) = highest priority (rank 1).
- After ANY successful acquisition off the waiver wire — a won waiver claim
  OR an instant free-agent pickup — the acquiring team drops to the bottom
  of priority. This keeps the "worst team picks first" fairness consistent
  regardless of which path the acquisition took.
- Free agents (no active waiver) can be picked up instantly.
"""

from datetime import datetime, timedelta, timezone

import database as db
from integrations import notifications as notif

PLAYER_SLOTS = ["Top", "Jungle", "Mid", "ADC", "Support", "Flex"]

# Compatible target slots for each player role
COMPATIBLE_SLOTS = {
    "Top":     ["Top", "Flex"],
    "Jungle":  ["Jungle", "Flex"],
    "Mid":     ["Mid", "Flex"],
    "ADC":     ["ADC", "Flex"],
    "Support": ["Support", "Flex"],
}


def _now_utc():
    return datetime.now(timezone.utc)


# ── Drop ──────────────────────────────────────────────────────────────────────

def drop_player(fantasy_team_id, player_id):
    """
    Remove a player from a roster and place them on waivers for 24 hours.
    Returns (success: bool, error: str|None)
    """
    slot = db.get_roster_slot_for_player(fantasy_team_id, player_id)
    if not slot:
        return False, "Player is not on your roster."

    now = _now_utc()
    window = int(db.get_league_settings().get("waiver_window_hours", 24))
    expires = now + timedelta(hours=window)

    db.null_roster_slot(fantasy_team_id, slot)
    db.insert_waiver(player_id, fantasy_team_id, now.isoformat(), expires.isoformat())
    return True, None


def drop_team_pick(fantasy_team_id):
    """
    Remove the Team slot pro team pick and place it on waivers for 24 hours.
    Returns (success: bool, error: str|None)
    """
    team_pick = db.get_roster_team_slot(fantasy_team_id)
    if not team_pick:
        return False, "You have no pro team pick to drop."

    now = _now_utc()
    window = int(db.get_league_settings().get("waiver_window_hours", 24))
    expires = now + timedelta(hours=window)

    db.null_roster_slot(fantasy_team_id, "Team")
    db.insert_waiver(
        player_id=None,
        dropped_by_team_id=fantasy_team_id,
        date_dropped=now.isoformat(),
        expires_at=expires.isoformat(),
        team_pick=team_pick,
    )
    return True, None


# ── Claim (waiver period) ──────────────────────────────────────────────────────

def claim_waiver_player(player_id, claiming_team_id, target_slot, drop_player_id=None):
    """
    Submit a pending claim for a player currently in their waiver period.
    Returns (success: bool, error: str|None)
    """
    if not db.is_player_on_active_waiver(player_id):
        return False, "Player is not on active waivers."

    player = db.get_player_by_id(player_id)
    if not player:
        return False, "Player not found."

    valid_slots = COMPATIBLE_SLOTS.get(player["role"], [])
    if target_slot not in valid_slots:
        return False, f"{player['player_name']} ({player['role']}) cannot fill the {target_slot} slot."

    if db.has_pending_claim(claiming_team_id, player_id):
        return False, "You already have a pending claim for this player."

    # Check roster fullness
    slot_map = db.get_roster_player_slots(claiming_team_id)
    filled_slots = {s for s, pid in slot_map.items() if pid is not None}
    roster_full = len(filled_slots) >= len(PLAYER_SLOTS)

    if roster_full:
        if not drop_player_id:
            return False, "Your roster is full — you must select a player to drop."
        drop_slot = db.get_roster_slot_for_player(claiming_team_id, drop_player_id)
        if not drop_slot:
            return False, "The player you want to drop is not on your roster."
    else:
        # Target slot must currently be empty, or drop_player_id must be in that slot
        current_in_target = slot_map.get(target_slot)
        if current_in_target is not None and current_in_target != drop_player_id:
            return False, f"Slot {target_slot} is occupied. Select a player to drop."

    now = _now_utc()
    db.insert_waiver_claim(
        player_id=player_id,
        claiming_team_id=claiming_team_id,
        target_slot=target_slot,
        drop_player_id=drop_player_id or None,
        submitted_at=now.isoformat(),
    )
    return True, None


# ── Instant free-agent pickup ─────────────────────────────────────────────────

def pickup_free_agent(player_id, claiming_team_id, target_slot, drop_player_id=None):
    """
    Instantly add a free agent to a roster.
    Returns (success: bool, error: str|None)
    """
    if db.is_player_on_active_waiver(player_id):
        return False, "Player is on waivers — submit a claim instead."

    # Verify player is actually free (not on any roster)
    all_drafted = db.get_all_drafted_player_ids()
    if player_id in all_drafted:
        return False, "Player is already on a roster."

    player = db.get_player_by_id(player_id)
    if not player:
        return False, "Player not found."

    valid_slots = COMPATIBLE_SLOTS.get(player["role"], [])

    slot_map = db.get_roster_player_slots(claiming_team_id)
    filled_slots = {s for s, pid in slot_map.items() if pid is not None}
    roster_full = len(filled_slots) >= len(PLAYER_SLOTS)

    if roster_full:
        if not drop_player_id:
            return False, "Your roster is full — you must select a player to drop."
        ok, err = drop_player(claiming_team_id, drop_player_id)
        if not ok:
            return False, err
        # Refresh after drop and auto-assign to best available compatible slot
        slot_map = db.get_roster_player_slots(claiming_team_id)
        target_slot = next(
            (s for s in valid_slots if slot_map.get(s) is None),
            None,
        )
        if not target_slot:
            return False, (f"No compatible slot available for {player['player_name']} "
                           f"({player['role']}) after drop.")
    else:
        # Roster not full — target_slot must be empty
        if slot_map.get(target_slot) is not None:
            # Requested slot is occupied; fall back to first open compatible slot
            target_slot = next(
                (s for s in valid_slots if slot_map.get(s) is None),
                None,
            )
            if not target_slot:
                return False, "Your roster is full — you must select a player to drop."

    db.set_roster_slot_player(claiming_team_id, target_slot, player_id)
    db.insert_waiver_claim(
        player_id=player_id,
        claiming_team_id=claiming_team_id,
        target_slot=target_slot,
        drop_player_id=drop_player_id or None,
        submitted_at=_now_utc().isoformat(),
        status='successful',
    )
    _demote_claimer_to_bottom(claiming_team_id)
    return True, None


# ── Cancel claim ──────────────────────────────────────────────────────────────

def cancel_claim(claim_id, fantasy_team_id):
    """Cancel a pending waiver claim. Returns (success, error)."""
    claim = db.get_claim_by_id(claim_id)
    if not claim:
        return False, "Claim not found."
    if claim["claiming_team_id"] != fantasy_team_id:
        return False, "That is not your claim."
    if claim["status"] != "pending":
        return False, "Claim has already been processed."
    db.delete_waiver_claim(claim_id)
    return True, None


# ── Team pick waiver/pickup ───────────────────────────────────────────────────

def claim_waiver_team_pick(team_pick, claiming_team_id, drop_team_pick=None):
    """
    Submit a pending claim for a pro team pick currently in their waiver period.
    Returns (success: bool, error: str|None)
    """
    if not db.is_team_pick_on_active_waiver(team_pick):
        return False, f"{team_pick} is not on active waivers."

    if db.has_pending_team_claim(claiming_team_id, team_pick):
        return False, f"You already have a pending claim for {team_pick}."

    current = db.get_roster_team_slot(claiming_team_id)
    if current and not drop_team_pick:
        return False, f"Your Team slot is occupied by {current} — select it to drop."
    if drop_team_pick and current != drop_team_pick:
        return False, "The team you selected to drop is not in your Team slot."

    now = _now_utc()
    db.insert_waiver_claim(
        player_id=None,
        team_pick=team_pick,
        claiming_team_id=claiming_team_id,
        target_slot="Team",
        drop_player_id=None,
        drop_team_pick=drop_team_pick or None,
        submitted_at=now.isoformat(),
    )
    return True, None


def pickup_free_team(team_pick, claiming_team_id, drop_existing=False):
    """
    Instantly add a free agent pro team to the Team slot.
    Returns (success: bool, error: str|None)
    """
    if db.is_team_pick_on_active_waiver(team_pick):
        return False, f"{team_pick} is on waivers — submit a claim instead."

    drafted = db.get_drafted_team_picks()
    if team_pick in drafted:
        return False, f"{team_pick} is already on a roster."

    current = db.get_roster_team_slot(claiming_team_id)
    if current:
        if not drop_existing:
            return False, f"Your Team slot is occupied by {current} — drop them first."
        ok, err = drop_team_pick(claiming_team_id)
        if not ok:
            return False, err

    db.set_roster_slot_team_pick(claiming_team_id, team_pick)
    db.insert_waiver_claim(
        player_id=None,
        claiming_team_id=claiming_team_id,
        target_slot='Team',
        drop_player_id=None,
        submitted_at=_now_utc().isoformat(),
        team_pick=team_pick,
        drop_team_pick=current if drop_existing else None,
        status='successful',
    )
    _demote_claimer_to_bottom(claiming_team_id)
    return True, None


# ── Midnight processing ───────────────────────────────────────────────────────

def process_waivers(force=False):
    """
    Process waiver claims in priority order.
    force=True: process ALL pending waivers regardless of expiry (admin override).
    force=False (default): only process waivers whose window has closed.
    Returns number of items successfully claimed.
    """
    expired = db.get_all_pending_waivers() if force else db.get_expired_pending_waivers()
    if not expired:
        return 0

    now = _now_utc()
    conn = db.get_db()
    successful = 0
    notifications_to_send = []  # (team_id, player_id, success)

    for waiver in expired:
        is_team_waiver = bool(waiver["team_pick"])

        # Get all pending claims for this waiver item ordered by priority rank
        if is_team_waiver:
            claims = conn.execute(
                """
                SELECT wc.*, COALESCE(wp.priority_rank, 9999) AS priority_rank
                FROM waiver_claims wc
                LEFT JOIN waiver_priority wp ON wc.claiming_team_id = wp.fantasy_team_id
                WHERE wc.team_pick = ? AND wc.status = 'pending'
                ORDER BY priority_rank ASC, wc.submitted_at ASC
                """,
                (waiver["team_pick"],),
            ).fetchall()
        else:
            player_id = waiver["player_id"]
            claims = conn.execute(
                """
                SELECT wc.*, COALESCE(wp.priority_rank, 9999) AS priority_rank
                FROM waiver_claims wc
                LEFT JOIN waiver_priority wp ON wc.claiming_team_id = wp.fantasy_team_id
                WHERE wc.player_id = ? AND wc.status = 'pending'
                ORDER BY priority_rank ASC, wc.submitted_at ASC
                """,
                (player_id,),
            ).fetchall()

        claimed = False
        successful_team_id = None
        for claim in claims:
            if _try_execute_claim(claim, conn, now):
                conn.execute(
                    "UPDATE waiver_claims SET status = 'successful' WHERE id = ?",
                    (claim["id"],),
                )
                _move_to_priority_bottom(claim["claiming_team_id"], conn)
                claimed = True
                successful_team_id = claim["claiming_team_id"]
                successful += 1
                break

        display_name = waiver["display_name"]
        if claimed:
            # Fail all other pending claims for this waiver item
            if is_team_waiver:
                conn.execute(
                    "UPDATE waiver_claims SET status = 'failed' WHERE team_pick = ? AND status = 'pending'",
                    (waiver["team_pick"],),
                )
            else:
                conn.execute(
                    "UPDATE waiver_claims SET status = 'failed' WHERE player_id = ? AND status = 'pending'",
                    (waiver["player_id"],),
                )
            notifications_to_send.append((successful_team_id, display_name, True))
            for c in claims:
                if c["claiming_team_id"] != successful_team_id:
                    notifications_to_send.append((c["claiming_team_id"], display_name, False))

        # Mark waiver cleared regardless
        conn.execute(
            "UPDATE waivers SET status = 'cleared' WHERE id = ?",
            (waiver["waiver_id"],),
        )

    conn.commit()
    conn.close()

    # Send notifications after DB commit
    for team_id, display_name, success in notifications_to_send:
        if success:
            msg = (f"Your waiver claim for {display_name} was successful — "
                   f"they've been added to your roster!")
            notif.notify_team(team_id, "Waiver Claim Successful", msg)
        else:
            msg = (f"Your waiver claim for {display_name} was unsuccessful — "
                   f"another team had higher priority.")
            notif.notify_team(team_id, "Waiver Claim Unsuccessful", msg)

    return successful


def _try_execute_claim(claim, conn, now):
    """
    Attempt to execute a single waiver claim within an open connection.
    Returns True if successful.
    """
    if claim["team_pick"]:
        return _try_execute_team_claim(claim, conn, now)

    team_id       = claim["claiming_team_id"]
    player_id     = claim["player_id"]
    target_slot   = claim["target_slot"]
    drop_player_id = claim["drop_player_id"]

    # Current roster (player slots only)
    roster_rows = conn.execute(
        "SELECT slot, player_id FROM draft_picks WHERE fantasy_team_id = ? AND slot != 'Team'",
        (team_id,),
    ).fetchall()
    slot_to_player = {r["slot"]: r["player_id"] for r in roster_rows}

    # Validate everything up front — if the claim can't succeed, we must not
    # perform the drop, otherwise a failed claim silently strips the dropped
    # player from the roster.
    drop_slot = None
    if drop_player_id:
        drop_slot = next(
            (s for s, pid in slot_to_player.items() if pid == drop_player_id), None
        )
        if drop_slot is None:
            return False  # player already gone from this team

    current_in_target = slot_to_player.get(target_slot)
    if current_in_target is not None and current_in_target != drop_player_id:
        return False  # target occupied by someone who isn't being dropped

    if drop_player_id:
        conn.execute(
            "UPDATE draft_picks SET player_id = NULL, team_pick = NULL WHERE fantasy_team_id = ? AND slot = ?",
            (team_id, drop_slot),
        )
        _window = int(db.get_league_settings().get("waiver_window_hours", 24))
        expires = (now + timedelta(hours=_window)).isoformat()
        conn.execute(
            """
            INSERT INTO waivers (player_id, team_pick, dropped_by_team_id, date_dropped, expires_at, status)
            VALUES (?, NULL, ?, ?, ?, 'pending')
            """,
            (drop_player_id, team_id, now.isoformat(), expires),
        )

    conn.execute(
        """
        INSERT INTO draft_picks (fantasy_team_id, slot, player_id) VALUES (?, ?, ?)
        ON CONFLICT(fantasy_team_id, slot) DO UPDATE SET player_id = excluded.player_id
        """,
        (team_id, target_slot, player_id),
    )
    return True


def _try_execute_team_claim(claim, conn, now):
    """Execute a team-pick waiver claim. Returns True if successful."""
    team_id        = claim["claiming_team_id"]
    team_pick      = claim["team_pick"]
    drop_team_pick = claim["drop_team_pick"]

    # Current Team slot
    row = conn.execute(
        "SELECT team_pick FROM draft_picks WHERE fantasy_team_id = ? AND slot = 'Team'",
        (team_id,),
    ).fetchone()
    current = row["team_pick"] if row else None

    if drop_team_pick:
        if current != drop_team_pick:
            return False  # they no longer have the team they said they'd drop
        # Drop: null team slot, add to waivers
        conn.execute(
            "UPDATE draft_picks SET team_pick = NULL, player_id = NULL WHERE fantasy_team_id = ? AND slot = 'Team'",
            (team_id,),
        )
        _window = int(db.get_league_settings().get("waiver_window_hours", 24))
        expires = (now + timedelta(hours=_window)).isoformat()
        conn.execute(
            """
            INSERT INTO waivers (player_id, team_pick, dropped_by_team_id, date_dropped, expires_at, status)
            VALUES (NULL, ?, ?, ?, ?, 'pending')
            """,
            (drop_team_pick, team_id, now.isoformat(), expires),
        )
        current = None

    if current is not None:
        return False  # slot still occupied

    conn.execute(
        """
        INSERT INTO draft_picks (fantasy_team_id, slot, team_pick, player_id)
        VALUES (?, 'Team', ?, NULL)
        ON CONFLICT(fantasy_team_id, slot) DO UPDATE SET
            team_pick = excluded.team_pick, player_id = NULL
        """,
        (team_id, team_pick),
    )
    return True


def _demote_claimer_to_bottom(team_id):
    """Public-API wrapper: push team to last place in waiver priority using
    its own connection. Used by instant free-agent pickups that don't already
    hold the process_waivers connection open."""
    conn = db.get_db()
    try:
        _move_to_priority_bottom(team_id, conn)
        conn.commit()
    finally:
        conn.close()


def _move_to_priority_bottom(team_id, conn):
    """After a successful claim, push team to last place in waiver priority."""
    max_rank = conn.execute(
        "SELECT MAX(priority_rank) AS mx FROM waiver_priority"
    ).fetchone()["mx"] or 0

    conn.execute(
        """
        INSERT INTO waiver_priority (fantasy_team_id, priority_rank) VALUES (?, ?)
        ON CONFLICT(fantasy_team_id) DO UPDATE SET priority_rank = excluded.priority_rank
        """,
        (team_id, max_rank + 1),
    )
    # Re-normalize so ranks stay contiguous
    teams = conn.execute(
        "SELECT fantasy_team_id FROM waiver_priority ORDER BY priority_rank ASC"
    ).fetchall()
    for i, t in enumerate(teams, start=1):
        conn.execute(
            "UPDATE waiver_priority SET priority_rank = ? WHERE fantasy_team_id = ?",
            (i, t["fantasy_team_id"]),
        )


# ── Priority initialisation ───────────────────────────────────────────────────

def init_waiver_priority():
    """
    Initialise (or reset) waiver priority based on current season standings.
    Lowest total fantasy points = rank 1 (highest priority).
    """
    conn = db.get_db()
    teams = conn.execute(
        """
        SELECT ft.id,
               COALESCE(SUM(fs.points), 0) AS total_points
        FROM fantasy_teams ft
        LEFT JOIN fantasy_scores fs ON ft.id = fs.fantasy_team_id
        GROUP BY ft.id
        ORDER BY total_points ASC   -- worst first → rank 1
        """
    ).fetchall()
    conn.close()

    for rank, team in enumerate(teams, start=1):
        db.upsert_waiver_priority(team["id"], rank)

    return len(teams)
