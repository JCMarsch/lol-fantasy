"""Database access: rosters domain.

Extracted from database/__init__.py. Re-exported by database/__init__.py
so callers still write `import database as db; db.fn(...)`.
"""

from ._connection import get_db
from ._common import _SLOT_ORDER_CASE


def get_roster(fantasy_team_id):
    conn = get_db()
    rows = conn.execute(
        f"""
        SELECT dp.slot, dp.player_id, dp.team_pick, p.player_name, p.team_name, p.role, p.image_url
        FROM draft_picks dp
        LEFT JOIN players p ON dp.player_id = p.id
        WHERE dp.fantasy_team_id = ?
        ORDER BY {_SLOT_ORDER_CASE.format(col='dp.slot')}
        """,
        (fantasy_team_id,),
    ).fetchall()
    conn.close()
    return rows


def set_draft_pick(fantasy_team_id, slot, player_id, team_pick=None):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO draft_picks (fantasy_team_id, slot, player_id, team_pick)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(fantasy_team_id, slot) DO UPDATE SET
                player_id = excluded.player_id,
                team_pick = excluded.team_pick
            """,
            (fantasy_team_id, slot, player_id, team_pick),
        )
        conn.commit()
    finally:
        conn.close()


def get_all_drafted_player_ids():
    """Return set of player_ids already in any draft_picks row."""
    conn = get_db()
    rows = conn.execute(
        "SELECT player_id FROM draft_picks WHERE player_id IS NOT NULL"
    ).fetchall()
    conn.close()
    return {r["player_id"] for r in rows}


def get_drafted_team_picks():
    """Return set of pro team names already chosen for a Team slot."""
    conn = get_db()
    rows = conn.execute(
        "SELECT team_pick FROM draft_picks WHERE team_pick IS NOT NULL"
    ).fetchall()
    conn.close()
    return {r["team_pick"] for r in rows}


def clear_draft_picks():
    conn = get_db()
    try:
        conn.execute("DELETE FROM draft_picks")
        conn.commit()
    finally:
        conn.close()


# ── Game Results ──────────────────────────────────────────────────────────────


def get_roster_slot_for_player(fantasy_team_id, player_id):
    """Returns the slot name for a player on a team, or None."""
    conn = get_db()
    row = conn.execute(
        "SELECT slot FROM draft_picks WHERE fantasy_team_id = ? AND player_id = ?",
        (fantasy_team_id, player_id),
    ).fetchone()
    conn.close()
    return row["slot"] if row else None


def null_roster_slot(fantasy_team_id, slot):
    """Set player_id = NULL (and team_pick = NULL for Team slot) for a slot."""
    conn = get_db()
    try:
        conn.execute(
            "UPDATE draft_picks SET player_id = NULL, team_pick = NULL WHERE fantasy_team_id = ? AND slot = ?",
            (fantasy_team_id, slot),
        )
        conn.commit()
    finally:
        conn.close()


def set_roster_slot_player(fantasy_team_id, slot, player_id):
    """Assign a player_id to a slot. Uses upsert to handle missing rows."""
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO draft_picks (fantasy_team_id, slot, player_id)
            VALUES (?, ?, ?)
            ON CONFLICT(fantasy_team_id, slot) DO UPDATE SET player_id = excluded.player_id
            """,
            (fantasy_team_id, slot, player_id),
        )
        conn.commit()
    finally:
        conn.close()


def get_roster_player_slots(fantasy_team_id):
    """Returns {slot: player_id} for all non-Team slots."""
    conn = get_db()
    rows = conn.execute(
        "SELECT slot, player_id FROM draft_picks WHERE fantasy_team_id = ? AND slot != 'Team'",
        (fantasy_team_id,),
    ).fetchall()
    conn.close()
    return {r["slot"]: r["player_id"] for r in rows}


# ── Waivers ───────────────────────────────────────────────────────────────────


def get_roster_team_slot(fantasy_team_id):
    """Returns the pro team name in the Team slot, or None."""
    conn = get_db()
    row = conn.execute(
        "SELECT team_pick FROM draft_picks WHERE fantasy_team_id = ? AND slot = 'Team'",
        (fantasy_team_id,),
    ).fetchone()
    conn.close()
    return row["team_pick"] if row else None


def set_roster_slot_team_pick(fantasy_team_id, team_pick):
    """Upsert the Team slot with a pro team name (clears player_id)."""
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO draft_picks (fantasy_team_id, slot, team_pick, player_id)
            VALUES (?, 'Team', ?, NULL)
            ON CONFLICT(fantasy_team_id, slot) DO UPDATE SET
                team_pick = excluded.team_pick, player_id = NULL
            """,
            (fantasy_team_id, team_pick),
        )
        conn.commit()
    finally:
        conn.close()


def get_free_pro_teams():
    """Pro team names not on any roster and not on active waivers."""
    conn = get_db()
    drafted = {r[0] for r in conn.execute(
        "SELECT team_pick FROM draft_picks WHERE team_pick IS NOT NULL"
    ).fetchall()}
    on_waiver = {r[0] for r in conn.execute(
        "SELECT team_pick FROM waivers WHERE team_pick IS NOT NULL AND status = 'pending'"
    ).fetchall()}
    all_teams = [r[0] for r in conn.execute(
        "SELECT DISTINCT team_name FROM players ORDER BY team_name"
    ).fetchall()]
    conn.close()
    return [t for t in all_teams if t not in drafted and t not in on_waiver]


# ── Waiver / Transaction History ─────────────────────────────────────────────


def get_players_on_roster(team_id):
    """Player rows currently on a team (non-null player slots)."""
    conn = get_db()
    rows = conn.execute(
        f"""
        SELECT dp.slot, dp.player_id, p.player_name, p.role, p.team_name AS pro_team
        FROM draft_picks dp
        JOIN players p ON dp.player_id = p.id
        WHERE dp.fantasy_team_id = ? AND dp.player_id IS NOT NULL AND dp.slot != 'Team'
        ORDER BY {_SLOT_ORDER_CASE.format(col='dp.slot')}
        """,
        (team_id,),
    ).fetchall()
    conn.close()
    return rows


# ── Player Form ───────────────────────────────────────────────────────────────


def get_roster_player_stats(team_id, start_date=None, end_date=None):
    """
    Returns per-player game stats for all players on a team's roster,
    optionally filtered to a date range.

    For player slots: {player_name: {games, avg_kills, avg_deaths, avg_assists,
                                     avg_cs, win_pct, avg_pts}}
    For the Team slot (pro team): keyed by team_pick name with
                                  {games, wins, losses, barons, dragons, win_pct, approx_pts}
    Returns a flat dict keyed by player_name or team_pick name.
    """
    conn = get_db()
    roster = conn.execute(
        "SELECT slot, player_id, team_pick FROM draft_picks WHERE fantasy_team_id = ?",
        (team_id,),
    ).fetchall()
    conn.close()

    result = {}
    date_filter = ""
    params_extra = []
    if start_date and end_date:
        date_filter = " AND gr.date BETWEEN ? AND ?"
        params_extra = [start_date, end_date]

    for row in roster:
        if row["slot"] == "Team" and row["team_pick"]:
            tname = row["team_pick"]
            conn2 = get_db()
            r = conn2.execute(
                f"""
                SELECT COUNT(*) AS games, SUM(win) AS wins,
                       COUNT(*) - SUM(win) AS losses,
                       SUM(barons) AS barons, SUM(dragons) AS dragons,
                       ROUND(AVG(CASE WHEN win THEN 100.0 ELSE 0 END), 0) AS win_pct,
                       SUM(win)*5 + SUM(barons) + SUM(dragons) AS approx_pts
                FROM game_results gr
                WHERE gr.player_name = gr.team_name AND gr.team_name = ?
                {date_filter}
                """,
                [tname] + params_extra,
            ).fetchone()
            conn2.close()
            if r:
                result[tname] = dict(r)
        elif row["player_id"]:
            conn3 = get_db()
            pname = conn3.execute(
                "SELECT player_name FROM players WHERE id = ?", (row["player_id"],)
            ).fetchone()
            conn3.close()
            if not pname:
                continue
            pname = pname["player_name"]
            conn4 = get_db()
            r = conn4.execute(
                f"""
                SELECT COUNT(*) AS games,
                       ROUND(AVG(kills),   2) AS avg_kills,
                       ROUND(AVG(deaths),  2) AS avg_deaths,
                       ROUND(AVG(assists), 2) AS avg_assists,
                       ROUND(AVG(cs),      0) AS avg_cs,
                       ROUND(AVG(CASE WHEN win THEN 100.0 ELSE 0 END), 0) AS win_pct,
                       ROUND(AVG(
                           kills*3.0 + deaths*(-1.0) + assists*1.5 +
                           (cs/10.0)*0.5 + CASE WHEN win THEN 2.0 ELSE 0.0 END
                       ), 2) AS avg_pts
                FROM game_results gr
                WHERE gr.player_name = ? AND gr.player_name != gr.team_name
                {date_filter}
                """,
                [pname] + params_extra,
            ).fetchone()
            conn4.close()
            if r:
                result[pname] = dict(r)
    return result


def get_team_filled_slots(team_id):
    """Return set of slot names that already have a pick for this team."""
    conn = get_db()
    rows = conn.execute(
        """SELECT slot FROM draft_picks
           WHERE fantasy_team_id = ?
             AND (player_id IS NOT NULL OR team_pick IS NOT NULL)""",
        (team_id,),
    ).fetchall()
    conn.close()
    return {r["slot"] for r in rows}


def find_slot_for_player(team_id, player_role):
    """
    Given a player role, return the slot they should fill, or None if no room.
    Priority: exact role slot first, then Flex.
    """
    filled = get_team_filled_slots(team_id)
    if player_role not in filled:
        return player_role
    if "Flex" not in filled:
        return "Flex"
    return None


# ── Draft Queue ────────────────────────────────────────────────────────────────


def get_draft_queue(team_id):
    """Return ordered list of queued entries (players or pro teams) for this team."""
    conn = get_db()
    rows = conn.execute(
        """SELECT q.rank, q.player_id, q.team_pick,
                  p.player_name, p.team_name AS pro_team, p.role
           FROM draft_queue q
           LEFT JOIN players p ON p.id = q.player_id
           WHERE q.team_id = ?
           ORDER BY q.rank""",
        (team_id,),
    ).fetchall()
    conn.close()
    return rows


def set_draft_queue(team_id, queue_items):
    """Replace the entire queue. Each item is 'p:<player_id>' or 't:<team_name>'."""
    conn = get_db()
    try:
        conn.execute("DELETE FROM draft_queue WHERE team_id = ?", (team_id,))
        for rank, item in enumerate(queue_items):
            try:
                if item.startswith("p:"):
                    pid = int(item[2:])
                    conn.execute(
                        "INSERT INTO draft_queue (team_id, player_id, rank) VALUES (?, ?, ?)",
                        (team_id, pid, rank),
                    )
                elif item.startswith("t:"):
                    team_name = item[2:]
                    conn.execute(
                        "INSERT INTO draft_queue (team_id, team_pick, rank) VALUES (?, ?, ?)",
                        (team_id, team_name, rank),
                    )
            except Exception:
                pass
        conn.commit()
    finally:
        conn.close()


def clear_all_draft_queues():
    """Remove all entries from draft_queue (used on full draft reset)."""
    conn = get_db()
    try:
        conn.execute("DELETE FROM draft_queue")
        conn.commit()
    finally:
        conn.close()


def remove_from_all_queues(player_id):
    """Remove a drafted player from every team's queue."""
    conn = get_db()
    try:
        conn.execute("DELETE FROM draft_queue WHERE player_id = ?", (player_id,))
        conn.commit()
    finally:
        conn.close()


def remove_team_from_all_queues(team_name):
    """Remove a drafted pro team from every team's queue."""
    conn = get_db()
    try:
        conn.execute("DELETE FROM draft_queue WHERE team_pick = ?", (team_name,))
        conn.commit()
    finally:
        conn.close()


def get_best_autopick(team_id, drafted_player_ids, drafted_team_names=None):
    """
    Return the best autopick for a team (free-pick draft).
    Priority:
      1. Team's queue: first player that can still be placed in an empty slot.
      2. Pro team pick if Team slot is empty and no players left to place.
      3. Fallback: first alphabetical available player that fits an empty slot.
    Returns dict with 'type' ('player'|'team') and 'player_id'/'team_pick', or None.
    """
    filled       = get_team_filled_slots(team_id)
    drafted_set  = set(drafted_player_ids)
    drafted_names = set(drafted_team_names or [])

    # Helper: can this player role be placed?
    def can_place(role):
        return role not in filled or "Flex" not in filled

    conn = get_db()

    # 1. Walk queue in rank order — each entry is a player or a pro team
    queue = conn.execute(
        """SELECT q.player_id, q.team_pick, p.role
           FROM draft_queue q
           LEFT JOIN players p ON p.id = q.player_id
           WHERE q.team_id = ?
           ORDER BY q.rank""",
        (team_id,),
    ).fetchall()

    for row in queue:
        if row["player_id"] is not None:
            # Player queue entry
            if row["player_id"] not in drafted_set and can_place(row["role"]):
                conn.close()
                return {"type": "player", "player_id": row["player_id"]}
        elif row["team_pick"] is not None:
            # Pro team queue entry — only valid when Team slot is empty
            if "Team" not in filled and row["team_pick"] not in drafted_names:
                conn.close()
                return {"type": "team", "team_pick": row["team_pick"]}

    # 3. Fallback: highest projected points player that fits an open slot
    players = conn.execute(
        """SELECT p.id, p.role,
                  COALESCE(AVG(
                      gr.kills * 3.0 + gr.deaths * (-1.0) + gr.assists * 1.5 +
                      (gr.cs / 10.0) * 0.5 + CASE WHEN gr.win THEN 2.0 ELSE 0.0 END
                  ), 0) AS avg_pts
           FROM players p
           LEFT JOIN game_results gr
               ON gr.player_name = p.player_name
              AND gr.player_name != gr.team_name
           GROUP BY p.id
           ORDER BY avg_pts DESC"""
    ).fetchall()
    conn.close()

    for p in players:
        if p["id"] not in drafted_set and can_place(p["role"]):
            return {"type": "player", "player_id": p["id"]}

    # 4. Team slot fallback: pick highest-scoring available pro team
    if "Team" not in filled:
        conn2 = get_db()
        teams = conn2.execute(
            """SELECT gr.team_name,
                      SUM(CASE WHEN gr.player_name = gr.team_name
                               THEN gr.win * 5 + gr.barons + gr.dragons
                               ELSE 0 END) AS approx_pts
               FROM game_results gr
               GROUP BY gr.team_name
               ORDER BY approx_pts DESC"""
        ).fetchall()
        conn2.close()
        for t in teams:
            if t["team_name"] not in drafted_names:
                return {"type": "team", "team_pick": t["team_name"]}

    return None


# ── Week helpers ──────────────────────────────────────────────────────────────
