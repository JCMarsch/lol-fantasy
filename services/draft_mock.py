"""Practice drafts. They run the very same engine as the real one, so practising tests the real thing.

A practice draft is a row in `drafts` with kind = 'mock'. It writes nothing outside the draft tables:
no rosters, no waiver order, no league status. Everyone has at most one; starting a new one deletes
the old one.
"""

from database import connection as db
from services import draft
from services.draft_board import DraftError, get_seats


def start_alone(league_id, team_id, user_id, points, now=None):
    """One manager against bots that play the other teams. It starts at once. Returns the draft's id."""
    with db.transaction():
        draft_id = _create(league_id, user_id, humans=[team_id])
        draft.kick_off(league_id, draft_id, points, user_id, now)
        return draft_id


def open_for_everyone(league_id, user_id):
    """A rehearsal for the whole group, with its own lobby. The commissioner starts it like the real one."""
    with db.transaction():
        real_id = draft.open_lobby(league_id)
        mock_id = _create(league_id, user_id, humans=[seat["team_id"] for seat in get_seats(league_id, real_id)])
        draft.log(league_id, real_id, "rehearsal", draft.now_ms(), user_id)      # so the open lobbies notice it
        return mock_id


def _create(league_id, user_id, humans):
    """Same seats and same lists as the real draft, so people practise what they will really do."""
    if db.one("SELECT status FROM leagues WHERE id = ?", (league_id,))["status"] == "complete":
        raise DraftError("season_over")
    real_id = draft.open_lobby(league_id)
    end(league_id, user_id)
    db.query("INSERT INTO drafts (league_id, kind, created_by) VALUES (?, 'mock', ?)", (league_id, user_id))
    mock_id = mine(league_id, user_id)["id"]

    for seat in get_seats(league_id, real_id):
        draft.add_seat(league_id, mock_id, seat["team_id"], is_bot=seat["team_id"] not in humans)
    if draft.order_is_set(league_id, real_id):           # otherwise kick_off() draws one for practice
        draft.log(league_id, mock_id, "order", draft.now_ms(), user_id)
    for team_id in humans:
        _copy_list(league_id, real_id, mock_id, team_id)
    return mock_id


def _copy_list(league_id, from_draft, to_draft, team_id):
    db.query("""INSERT INTO draft_queue_items (league_id, draft_id, team_id, position, player_id, pro_team_id)
                SELECT league_id, ?, team_id, position, player_id, pro_team_id FROM draft_queue_items
                WHERE league_id = ? AND draft_id = ? AND team_id = ?""",
             (to_draft, league_id, from_draft, team_id))


def mine(league_id, user_id):
    """The practice draft this person started, or None."""
    return db.one("SELECT * FROM drafts WHERE league_id = ? AND kind = 'mock' AND created_by = ?",
                  (league_id, user_id))


def playing_in(league_id, team_id):
    """The id of an unfinished practice draft with this team in it, or None. The newest if there are two."""
    return db.one("""SELECT MAX(d.id) AS id FROM drafts d
                     JOIN draft_teams s ON s.league_id = d.league_id AND s.draft_id = d.id
                     WHERE d.league_id = ? AND d.kind = 'mock' AND d.status <> 'complete'
                       AND s.team_id = ? AND s.is_bot = 0""", (league_id, team_id))["id"]


def end(league_id, user_id):
    """Delete it, with its picks, lists and events. A real draft can never be hit by this."""
    db.query("DELETE FROM drafts WHERE league_id = ? AND kind = 'mock' AND created_by = ?", (league_id, user_id))


def may_see(league_id, draft_row, team_id, user_id):
    """The real draft is for the whole league. A practice draft is for whoever started it and whoever plays in it."""
    if draft_row["kind"] == "real" or draft_row["created_by"] == user_id:
        return True
    return any(seat["team_id"] == team_id and not seat["is_bot"] for seat in get_seats(league_id, draft_row["id"]))
