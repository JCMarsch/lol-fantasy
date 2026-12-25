"""SQL for trades, what is in them, and the objections. Only SQL here: the rules are in services/trades.py."""

from database import connection as db
from database.moves import columns


def trade(league_id, trade_id):
    return db.one("SELECT * FROM trades WHERE league_id = ? AND id = ?", (league_id, trade_id))


def items(league_id, trade_id):
    """What changes hands, one row each: giver_id, player_id or pro_team_id, and the name."""
    return db.query("""SELECT i.*, COALESCE(p.name, t.name) AS name FROM trade_items i
                       LEFT JOIN players p ON p.id = i.player_id
                       LEFT JOIN pro_teams t ON t.id = i.pro_team_id
                       WHERE i.league_id = ? AND i.trade_id = ? ORDER BY i.rowid""", (league_id, trade_id))


def add_trade(league_id, from_team, to_team, note, gives, gets, now):
    """gives and gets are lists of items, seen from the team that makes the offer. Returns the id."""
    trade_id = db.one("""INSERT INTO trades (league_id, from_team_id, to_team_id, note, offered_at)
                         VALUES (?, ?, ?, ?, ?) RETURNING id""", (league_id, from_team, to_team, note, now))["id"]
    for giver, given in ((from_team, gives), (to_team, gets)):
        for item in given:
            db.query("INSERT INTO trade_items (league_id, trade_id, giver_id, player_id, pro_team_id) VALUES (?, ?, ?, ?, ?)",
                     (league_id, trade_id, giver, *columns(item)))
    return trade_id


def with_status(league_id, status):
    """All trades of the league that stand like this, the oldest first."""
    return db.query("SELECT * FROM trades WHERE league_id = ? AND status = ? ORDER BY id", (league_id, status))


def due(league_id, now):
    """Agreed trades whose time has come."""
    return db.query("""SELECT * FROM trades WHERE league_id = ? AND status = 'accepted' AND completes_at <= ?
                       ORDER BY completes_at, id""", (league_id, now))


def offers_of(league_id, team_id):
    """Offers to and from this team that nobody has answered yet, the newest first."""
    return db.query("""SELECT * FROM trades
                       WHERE league_id = ? AND status = 'offered' AND (from_team_id = ? OR to_team_id = ?)
                       ORDER BY id DESC""", (league_id, team_id, team_id))


def completed(league_id, how_many):
    return db.query("""SELECT * FROM trades WHERE league_id = ? AND status = 'completed'
                       ORDER BY resolved_at DESC, id DESC LIMIT ?""", (league_id, how_many))


def agree(league_id, trade_id, completes_at):
    db.query("UPDATE trades SET status = 'accepted', completes_at = ? WHERE league_id = ? AND id = ? AND status = 'offered'",
             (completes_at, league_id, trade_id))


def move_completion(league_id, trade_id, completes_at):
    db.query("UPDATE trades SET completes_at = ? WHERE league_id = ? AND id = ? AND status = 'accepted'",
             (completes_at, league_id, trade_id))


def mark_forced(league_id, trade_id, reason):
    """An agreed trade that already has a reason was put through by the commissioner. Nobody can object any more."""
    db.query("UPDATE trades SET reason = ? WHERE league_id = ? AND id = ? AND status = 'accepted'",
             (reason, league_id, trade_id))


def resolve(league_id, trade_id, status, reason, now):
    """The end of a trade. A reason that is there already stays if there is no new one."""
    db.query("""UPDATE trades SET status = ?, reason = COALESCE(?, reason), resolved_at = ?
                WHERE league_id = ? AND id = ? AND status IN ('offered', 'accepted')""",
             (status, reason, now, league_id, trade_id))


# ── Objections ───────────────────────────────────────────────────────────────

def save_vote(league_id, trade_id, team_id, objects):
    db.query("""INSERT INTO trade_votes (league_id, trade_id, fantasy_team_id, veto) VALUES (?, ?, ?, ?)
                ON CONFLICT DO UPDATE SET veto = excluded.veto""", (league_id, trade_id, team_id, int(objects)))


def objectors(league_id, trade_id):
    """Ids of the teams that object."""
    rows = db.query("SELECT fantasy_team_id FROM trade_votes WHERE league_id = ? AND trade_id = ? AND veto = 1",
                    (league_id, trade_id))
    return [row["fantasy_team_id"] for row in rows]


def number_of_teams(league_id):
    return db.one("SELECT COUNT(*) AS number FROM fantasy_teams WHERE league_id = ?", (league_id,))["number"]


# ── The deadline and the log ─────────────────────────────────────────────────

def week(league_id, week_no):
    return db.one("SELECT * FROM fantasy_weeks WHERE league_id = ? AND week_no = ?", (league_id, week_no))


def log(league_id, now, user_id, action, message):
    db.query("INSERT INTO league_log (league_id, at, user_id, action, message) VALUES (?, ?, ?, ?, ?)",
             (league_id, now, user_id, action, message))
