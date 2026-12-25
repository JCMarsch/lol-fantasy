"""SQL for adds, drops, claims and the waiver order. Only SQL here: what is allowed is in services/moves.py.

An item is ("player", 7) or ("team", 3), as in services/rosters.py.
"""

from database import connection as db


def columns(item):
    """(player_id, pro_team_id) for the database. (None, None) for no item."""
    if item is None:
        return None, None
    kind, number = item
    return (number, None) if kind == "player" else (None, number)


def item_in(row, start=""):
    """The item a row speaks of, or None. item_in(move, "add_") reads add_player_id and add_pro_team_id."""
    if row[start + "player_id"]:
        return ("player", row[start + "player_id"])
    if row[start + "pro_team_id"]:
        return ("team", row[start + "pro_team_id"])
    return None


# ── The league and its weeks ─────────────────────────────────────────────────

def league_status(league_id):
    return db.one("SELECT status FROM leagues WHERE id = ?", (league_id,))["status"]


def lock_at(league_id, moment):
    """The week that keeps rosters locked at this moment, or None."""
    return db.one("""SELECT * FROM fantasy_weeks
                     WHERE league_id = ? AND locks_at <= ? AND unlocks_at > ?""", (league_id, moment, moment))


def next_lock(league_id, now):
    row = db.one("SELECT MIN(locks_at) AS moment FROM fantasy_weeks WHERE league_id = ? AND locks_at > ?",
                 (league_id, now))
    return row["moment"]


def next_claim_run(league_id, after):
    """When the first weekly claim run after this moment is. None if none is planned."""
    row = db.one("""SELECT MIN(claims_at) AS moment FROM fantasy_weeks
                    WHERE league_id = ? AND claims_at > ? AND claims_done_at IS NULL""", (league_id, after))
    return row["moment"]


def next_open_week(league_id, moment, day):
    """The first week a roster made at this moment still counts for in full: it has not locked, or it has
    no lock and is not over on this day."""
    return db.one("""SELECT * FROM fantasy_weeks
                     WHERE league_id = ? AND finalised_at IS NULL AND ends_on >= ?
                       AND (locks_at > ? OR locks_at IS NULL)
                     ORDER BY week_no LIMIT 1""", (league_id, day, moment))


def weeks_from(league_id, week_no, how_many):
    return db.query("""SELECT * FROM fantasy_weeks
                       WHERE league_id = ? AND week_no >= ? AND finalised_at IS NULL
                       ORDER BY week_no LIMIT ?""", (league_id, week_no, how_many))


def has_begun(league_id, week_row, now):
    """Has a match of this week started?"""
    return db.one("""SELECT 1 FROM league_competitions lc JOIN pro_series s ON s.competition_id = lc.competition_id
                     WHERE lc.league_id = ? AND s.match_date BETWEEN ? AND ? AND s.state <> 'cancelled'
                       AND (s.starts_at <= ? OR s.state IN ('live', 'finished'))""",
                  (league_id, week_row["starts_on"], week_row["ends_on"], now)) is not None


def claim_runs_done(league_id, until, now):
    db.query("""UPDATE fantasy_weeks SET claims_done_at = ?
                WHERE league_id = ? AND claims_at <= ? AND claims_done_at IS NULL""", (now, league_id, until))


def weeks_to_wrap_up(league_id, now):
    """Weeks whose rosters have opened again, but after which the waiver order has not started again yet.
    A week without a lock counts once it is final."""
    return db.query("""SELECT * FROM fantasy_weeks
                       WHERE league_id = ? AND unlock_done_at IS NULL
                         AND (unlocks_at <= ? OR (unlocks_at IS NULL AND finalised_at IS NOT NULL))
                       ORDER BY week_no""", (league_id, now))


def next_week_is_moving(league_id, week_no, now):
    """Has the claim run or the lock of a later week come?"""
    return db.one("""SELECT 1 FROM fantasy_weeks
                     WHERE league_id = ? AND week_no > ? AND (claims_at <= ? OR locks_at <= ?)""",
                  (league_id, week_no, now, now)) is not None


def wrapped_up(league_id, week_no, now):
    db.query("UPDATE fantasy_weeks SET unlock_done_at = ? WHERE league_id = ? AND week_no <= ? AND unlock_done_at IS NULL",
             (now, league_id, week_no))


# ── Teams and the waiver order ───────────────────────────────────────────────

def waiver_order(league_id):
    """Team ids, first choice first. Teams that never got a place come last."""
    rows = db.query("SELECT id FROM fantasy_teams WHERE league_id = ? ORDER BY waiver_rank IS NULL, waiver_rank, id",
                    (league_id,))
    return [row["id"] for row in rows]


def save_waiver_order(league_id, team_ids):
    for rank, team_id in enumerate(team_ids, 1):
        db.query("UPDATE fantasy_teams SET waiver_rank = ? WHERE league_id = ? AND id = ?", (rank, league_id, team_id))


def managers(league_id):
    """{team id: the name of the person who runs it}. A team without anybody is not in it."""
    rows = db.query("""SELECT m.fantasy_team_id AS team_id, u.display_name FROM league_members m
                       JOIN users u ON u.id = m.user_id
                       WHERE m.league_id = ? AND m.fantasy_team_id IS NOT NULL ORDER BY m.joined_at DESC""", (league_id,))
    return {row["team_id"]: row["display_name"] for row in rows}


def people_of(league_id, team_id):
    """User ids of everybody who runs this team, for messages."""
    rows = db.query("SELECT user_id FROM league_members WHERE league_id = ? AND fantasy_team_id = ?", (league_id, team_id))
    return [row["user_id"] for row in rows]


# ── Who is where ─────────────────────────────────────────────────────────────

def names(items):
    """{item: name} for these players and pro teams."""
    found = {}
    for kind, table in (("player", "players"), ("team", "pro_teams")):
        numbers = sorted({number for a_kind, number in items if a_kind == kind})
        marks = ", ".join("?" * len(numbers))
        for row in db.query(f"SELECT id, name FROM {table} WHERE id IN ({marks})", numbers):
            found[kind, row["id"]] = row["name"]
    return found


def roster(league_id, team_id):
    """The team now, one row per filled slot, with names."""
    return db.query("""SELECT r.*, COALESCE(p.name, t.name) AS name FROM roster_now r
                       LEFT JOIN players p ON p.id = r.player_id
                       LEFT JOIN pro_teams t ON t.id = r.pro_team_id
                       WHERE r.league_id = ? AND r.fantasy_team_id = ? ORDER BY r.slot""", (league_id, team_id))


def owner(league_id, item):
    """The id of the fantasy team that has it, or None."""
    row = db.one("""SELECT fantasy_team_id FROM roster_now
                    WHERE league_id = ? AND (player_id = ? OR pro_team_id = ?)""", (league_id, *columns(item)))
    return row["fantasy_team_id"] if row else None


def role_in_pool(league_id, item):
    """The role of somebody who can be added now, or None if he is not in the pool."""
    if item[0] == "player":
        row = db.one("SELECT role FROM league_players WHERE league_id = ? AND player_id = ?", (league_id, item[1]))
        return row["role"] if row else None
    row = db.one("SELECT 1 FROM league_pro_teams WHERE league_id = ? AND pro_team_id = ?", (league_id, item[1]))
    return "Team" if row else None


def known_role(league_id, item):
    """The last role he had in this league, for somebody who may have left since. None if nobody ever had him."""
    row = db.one("""SELECT role FROM roster_spots WHERE league_id = ? AND (player_id = ? OR pro_team_id = ?)
                    ORDER BY from_date DESC, id DESC LIMIT 1""", (league_id, *columns(item)))
    return row["role"] if row else role_in_pool(league_id, item)


def in_agreed_trade(league_id, item):
    """Is it part of a trade that both managers have agreed to, but that has not gone through yet?"""
    return db.one("""SELECT t.id FROM trades t JOIN trade_items i ON i.league_id = t.league_id AND i.trade_id = t.id
                     WHERE t.league_id = ? AND t.status = 'accepted' AND (i.player_id = ? OR i.pro_team_id = ?)""",
                  (league_id, *columns(item))) is not None


# ── Waivers ──────────────────────────────────────────────────────────────────

def open_waiver(league_id, item):
    return db.one("""SELECT * FROM waivers
                     WHERE league_id = ? AND status = 'open' AND (player_id = ? OR pro_team_id = ?)""",
                  (league_id, *columns(item)))


def open_waivers(league_id):
    """Everybody on waivers, the first to be settled first. Not somebody whom the commissioner has given to a team
    meanwhile (rosters.correct)."""
    return db.query("""SELECT w.*, COALESCE(p.name, t.name) AS name FROM waivers w
                       LEFT JOIN players p ON p.id = w.player_id
                       LEFT JOIN pro_teams t ON t.id = w.pro_team_id
                       WHERE w.league_id = ? AND w.status = 'open'
                         AND NOT EXISTS (SELECT 1 FROM roster_now r WHERE r.league_id = w.league_id
                                         AND (r.player_id = w.player_id OR r.pro_team_id = w.pro_team_id))
                       ORDER BY w.clears_at, w.id""", (league_id,))


def start_waiver(league_id, item, team_id, now, clears_at):
    """He waits from now on. If he was already waiting, his time starts again and the claims for him stay."""
    waiting = open_waiver(league_id, item)
    if waiting:
        db.query("UPDATE waivers SET dropped_by_team_id = ?, dropped_at = ?, clears_at = ? WHERE league_id = ? AND id = ?",
                 (team_id, now, clears_at, league_id, waiting["id"]))
    else:
        db.query("""INSERT INTO waivers (league_id, player_id, pro_team_id, dropped_by_team_id, dropped_at, clears_at)
                    VALUES (?, ?, ?, ?, ?, ?)""", (league_id, *columns(item), team_id, now, clears_at))


def follow_the_claim_runs(league_id):
    """The fixture list can move a claim run. Everybody on waivers waits for the first run after he was dropped."""
    db.query("""UPDATE waivers SET clears_at = COALESCE(
                    (SELECT MIN(w.claims_at) FROM fantasy_weeks w
                     WHERE w.league_id = waivers.league_id AND w.claims_done_at IS NULL
                       AND w.claims_at > waivers.dropped_at), clears_at)
                WHERE league_id = ? AND status = 'open'""", (league_id,))


def waivers_due(league_id, until):
    return db.query("SELECT * FROM waivers WHERE league_id = ? AND status = 'open' AND clears_at <= ? ORDER BY clears_at, id",
                    (league_id, until))


def end_waiver(league_id, waiver_id, status):
    db.query("UPDATE waivers SET status = ? WHERE league_id = ? AND id = ? AND status = 'open'",
             (status, league_id, waiver_id))


# ── Moves ────────────────────────────────────────────────────────────────────

def add_move(league_id, team_id, kind, add, drop, waiver_id, status, user_id, now):
    """Write one move. Returns its id."""
    resolved_at = None if status in ("queued", "waiting") else now
    return db.one("""INSERT INTO roster_moves (league_id, fantasy_team_id, kind, add_player_id, add_pro_team_id,
                                               drop_player_id, drop_pro_team_id, waiver_id, status, submitted_by,
                                               submitted_at, resolved_at)
                     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id""",
                  (league_id, team_id, kind, *columns(add), *columns(drop), waiver_id, status, user_id, now,
                   resolved_at))["id"]


def move(league_id, move_id):
    return db.one("SELECT * FROM roster_moves WHERE league_id = ? AND id = ?", (league_id, move_id))


def open_moves(league_id, status):
    """All moves of the league that are 'queued' or 'waiting', in the order in which each team wants them tried."""
    return db.query("SELECT * FROM roster_moves WHERE league_id = ? AND status = ? ORDER BY id", (league_id, status))


def open_moves_of(league_id, team_id):
    return db.query("""SELECT m.*, w.clears_at FROM roster_moves m
                       LEFT JOIN waivers w ON w.league_id = m.league_id AND w.id = m.waiver_id
                       WHERE m.league_id = ? AND m.fantasy_team_id = ? AND m.status IN ('queued', 'waiting')
                       ORDER BY m.status, m.id""", (league_id, team_id))


def same_open_move(league_id, team_id, add, drop):
    """An open move of this team for the same player, or for a drop alone the same drop."""
    if add:
        return db.one("""SELECT * FROM roster_moves
                         WHERE league_id = ? AND fantasy_team_id = ? AND status IN ('queued', 'waiting')
                           AND (add_player_id = ? OR add_pro_team_id = ?)""", (league_id, team_id, *columns(add)))
    return db.one("""SELECT * FROM roster_moves
                     WHERE league_id = ? AND fantasy_team_id = ? AND status = 'queued' AND kind = 'drop'
                       AND (drop_player_id = ? OR drop_pro_team_id = ?)""", (league_id, team_id, *columns(drop)))


def change_drop(league_id, move_id, drop):
    db.query("UPDATE roster_moves SET drop_player_id = ?, drop_pro_team_id = ? WHERE league_id = ? AND id = ?",
             (*columns(drop), league_id, move_id))


def resolve_move(league_id, move_id, status, reason, now):
    """Close a move. One that is closed already stays as it is."""
    db.query("""UPDATE roster_moves SET status = ?, reason = ?, resolved_at = ?
                WHERE league_id = ? AND id = ? AND status IN ('queued', 'waiting')""",
             (status, reason, now, league_id, move_id))


def change_places(league_id, one, other):
    """Two open moves of a team trade places. The order is the order of their numbers, so what is in the rows
    changes hands. In between, the first one is set apart: a team may never have two claims for one player."""
    db.query("UPDATE roster_moves SET status = 'queued' WHERE league_id = ? AND id = ?", (league_id, one["id"]))
    for target, content in ((other["id"], one), (one["id"], other)):
        db.query("""UPDATE roster_moves SET kind = ?, add_player_id = ?, add_pro_team_id = ?, drop_player_id = ?,
                                            drop_pro_team_id = ?, waiver_id = ?, submitted_by = ?, submitted_at = ?
                    WHERE league_id = ? AND id = ?""",
                 (content["kind"], content["add_player_id"], content["add_pro_team_id"], content["drop_player_id"],
                  content["drop_pro_team_id"], content["waiver_id"], content["submitted_by"], content["submitted_at"],
                  league_id, target))
    db.query("UPDATE roster_moves SET status = ? WHERE league_id = ? AND id = ?", (one["status"], league_id, one["id"]))


def done_moves(league_id, how_many):
    """The latest moves that went through, the newest first."""
    return db.query("""SELECT * FROM roster_moves WHERE league_id = ? AND status = 'done'
                       ORDER BY resolved_at DESC, id DESC LIMIT ?""", (league_id, how_many))


def last_done(league_id, team_id):
    """The latest move of this team that went through, or None."""
    return db.one("""SELECT * FROM roster_moves WHERE league_id = ? AND fantasy_team_id = ? AND status = 'done'
                     ORDER BY resolved_at DESC, id DESC LIMIT 1""", (league_id, team_id))


def missed_moves_of(league_id, team_id, since):
    """What did not work out for this team lately. Nobody else gets to see it."""
    return db.query("""SELECT * FROM roster_moves
                       WHERE league_id = ? AND fantasy_team_id = ? AND status = 'failed' AND resolved_at >= ?
                       ORDER BY resolved_at DESC, id DESC""", (league_id, team_id, since))
