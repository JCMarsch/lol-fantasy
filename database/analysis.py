"""Database access: analysis domain.

Extracted from database/__init__.py. Re-exported by database/__init__.py
so callers still write `import database as db; db.fn(...)`.
"""

import os

from ._connection import get_db, _PROJECT_ROOT
from ._common import _SLOT_ORDER_CASE
from .rosters import get_roster


def get_roster_acquisition_types(team_id):
    """
    Returns a dict mapping each current roster member to how they were acquired.
    Keys: player_id (int) for player slots, ("team", pick_name) for Team slot.
    Values: 'draft' | 'waiver' | 'trade'

    Priority: trade > draft_state check > waiver_claims > default 'waiver'
    draft_state.json is the ground truth for original picks — anyone currently
    on a roster who was not in those picks for this team was picked up post-draft.
    """
    import json

    # draft_state.json must match where draft.py writes it — DATA_DIR env var
    # if set (fly.io uses /data), otherwise the project root. After the db
    # package split, dirname(__file__) points inside the package, so reach
    # for _PROJECT_ROOT instead.
    originally_drafted_names = set()  # player names originally drafted by this team
    data_dir = os.environ.get("DATA_DIR") or _PROJECT_ROOT
    draft_state_path = os.path.join(data_dir, "draft_state.json")
    if os.path.exists(draft_state_path):
        try:
            with open(draft_state_path) as f:
                ds = json.load(f)
            for p in ds.get("picks", []):
                if p.get("team_id") == team_id:
                    originally_drafted_names.add(p["player"])
        except Exception:
            pass

    conn = get_db()

    # Players received via completed trades
    trade_rows = conn.execute(
        """
        SELECT tp.player_id, tp.team_pick
        FROM trades t
        JOIN trade_players tp ON tp.trade_id = t.id
        WHERE t.status = 'accepted'
          AND (
            (t.receiving_team_id = ? AND tp.direction = 'offered') OR
            (t.offering_team_id  = ? AND tp.direction = 'requested')
          )
        """,
        (team_id, team_id),
    ).fetchall()
    conn.close()
    trade_player_ids = {r["player_id"] for r in trade_rows if r["player_id"]}
    trade_team_picks = {r["team_pick"] for r in trade_rows if r["team_pick"]}

    roster = get_roster(team_id)
    result = {}
    for row in roster:
        pid   = row["player_id"]
        pname = row["player_name"]
        pick  = row["team_pick"]
        if pid:
            if pid in trade_player_ids:
                result[pid] = "trade"
            elif pname in originally_drafted_names:
                result[pid] = "draft"
            else:
                result[pid] = "waiver"
        if pick:
            if pick in trade_team_picks:
                result[("team", pick)] = "trade"
            elif pick in originally_drafted_names:
                result[("team", pick)] = "draft"
            else:
                result[("team", pick)] = "waiver"
    return result


def get_transaction_history(team_id=None, limit=60):
    """
    Returns unified list of drops and successful pickups, newest first.
    If team_id is given, filters to that team's activity only.
    Each row: event_type ('drop'|'pickup'), event_date, team_name, owner_name,
              player_name, role, related_player_name (dropped/given up player).
    """
    conn = get_db()
    params = []

    drop_filter = ""
    if team_id:
        drop_filter = "AND w.dropped_by_team_id = ?"
        params.append(team_id)

    pickup_filter = ""
    if team_id:
        pickup_filter = "AND wc.claiming_team_id = ?"
        params.append(team_id)

    params.append(limit)

    sql = f"""
        SELECT
            'drop'         AS event_type,
            w.date_dropped AS event_date,
            ft.team_name,
            ft.owner_name,
            COALESCE(p.player_name, w.team_pick) AS player_name,
            COALESCE(p.role, 'Team')             AS role,
            NULL                                 AS related_player_name
        FROM waivers w
        LEFT JOIN players p   ON w.player_id          = p.id
        JOIN fantasy_teams ft ON w.dropped_by_team_id = ft.id
        WHERE 1=1 {drop_filter}

        UNION ALL

        SELECT
            'pickup'        AS event_type,
            wc.submitted_at AS event_date,
            ft.team_name,
            ft.owner_name,
            COALESCE(p.player_name, wc.team_pick)       AS player_name,
            COALESCE(p.role, 'Team')                    AS role,
            COALESCE(dp.player_name, wc.drop_team_pick) AS related_player_name
        FROM waiver_claims wc
        LEFT JOIN players p   ON wc.player_id        = p.id
        JOIN fantasy_teams ft ON wc.claiming_team_id = ft.id
        LEFT JOIN players dp  ON wc.drop_player_id   = dp.id
        WHERE wc.status = 'successful' {pickup_filter}

        ORDER BY event_date DESC
        LIMIT ?
    """
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return rows


# ── Waiver Priority ───────────────────────────────────────────────────────────
