"""Who holds which player on which day. This is the ONLY file that writes to `roster_spots`.

Words used here:
  item  = ("player", 7) or ("team", 3). A roster slot holds a player or a whole pro team.
  slots = the roster shape from the rules: [{"slot": "Mid", "roles": ["Mid"]}, ...]

A roster spot has a from date and a to date, so the roster of any past day can be read back.
"""

import sqlite3
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from database import connection as db
from database import moves as stored
from services import notify


class MoveError(Exception):
    """str(error) is a short code: not_on_roster, no_slot, not_available, already_owned, say_why."""


# ── Fitting players into slots ───────────────────────────────────────────────

def fit(slots, items):
    """Put items [(item, role), ...] into slots. Exact slots are filled first and Flex last, and
    people are moved around if that helps. Returns {slot: item}, or None if they cannot all fit."""
    strict_first = sorted(slots, key=lambda slot: len(slot["roles"]))
    holder = {}                                  # slot name -> position in `items`

    def place(i, tried):
        """Find a slot for item i, asking the one who sits there to move if necessary."""
        role = items[i][1]
        for slot in strict_first:
            name = slot["slot"]
            if role not in slot["roles"] or name in tried:
                continue
            tried.add(name)
            if name not in holder or place(holder[name], tried):
                holder[name] = i
                return True
        return False

    for i in range(len(items)):
        if not place(i, set()):
            return None
    return {name: items[i][0] for name, i in holder.items()}


# ── Reading ──────────────────────────────────────────────────────────────────

def on_day(league_id, day):
    """All roster spots of the league that counted on this day."""
    return db.query("""SELECT * FROM roster_spots
                       WHERE league_id = ? AND from_date <= ? AND (to_date IS NULL OR to_date >= ?)
                       ORDER BY fantasy_team_id, slot""", (league_id, day, day))


def _item_of(row):
    return ("player", row["player_id"]) if row["player_id"] else ("team", row["pro_team_id"])


def _columns(item):
    """(player_id, pro_team_id) for the database. One of the two is always None."""
    kind, number = item
    return (number, None) if kind == "player" else (None, number)


def _role(league_id, item):
    """His role, if he can join a team.

    Someone already on a roster (a trade) keeps his saved role, even if he has been benched since.
    Anyone else has to be in the pool now: active, and his pro team not knocked out.
    """
    player_id, pro_team_id = _columns(item)
    if player_id:
        row = (db.one("SELECT role FROM roster_now WHERE league_id = ? AND player_id = ?", (league_id, player_id))
               or db.one("SELECT role FROM league_players WHERE league_id = ? AND player_id = ?", (league_id, player_id)))
        role = row["role"] if row else None
    else:
        row = (db.one("SELECT 1 FROM roster_now WHERE league_id = ? AND pro_team_id = ?", (league_id, pro_team_id))
               or db.one("SELECT 1 FROM league_pro_teams WHERE league_id = ? AND pro_team_id = ?", (league_id, pro_team_id)))
        role = "Team" if row else None
    if role is None:
        raise MoveError("not_available")
    return role


# ── Changing rosters ─────────────────────────────────────────────────────────

def change(league_id, slots, changes, effective, how):
    """The one function behind every add, drop, claim, trade and draft.

    changes   = {team_id: (items leaving, items arriving)}
    effective = the first day the new roster counts, see effective_day()
    how       = 'draft', 'add', 'claim', 'trade' or 'commissioner', kept for the history page

    Either the whole move happens or none of it (raises MoveError).
    """
    with db.transaction():
        roles = {item: _role(league_id, item) for _, arriving in changes.values() for item in arriving}
        _save(league_id, slots, changes, roles, effective, how)


def _save(league_id, slots, changes, arriving_roles, effective, how):
    """change(), once the role of everybody who arrives is known: {item: role}.

    Every new line-up is worked out first. Only then are the rows written.
    """
    day_before = str(date.fromisoformat(effective) - timedelta(days=1))
    with db.transaction():
        plans = {team: _plan(league_id, slots, team, leaving, arriving, arriving_roles)
                 for team, (leaving, arriving) in changes.items()}
        # Everybody leaves before anybody arrives: in a trade a player cannot be in two places at once.
        for team, plan in plans.items():
            for slot, item in plan["old"].items():
                if plan["new"].get(slot) != item:
                    _close_spot(league_id, team, slot, day_before)
        for team, plan in plans.items():
            for slot, item in plan["new"].items():
                if plan["old"].get(slot) != item:
                    was_here = item in plan["old"].values()
                    _open_spot(league_id, team, slot, item, plan["roles"][item], effective,
                               "moved" if was_here else how)


def _plan(league_id, slots, team, leaving, arriving, arriving_roles):
    """One team's line-up before and after: {"old": {slot: item}, "new": {slot: item}, "roles": {item: role}}"""
    rows = db.query("SELECT * FROM roster_now WHERE league_id = ? AND fantasy_team_id = ?", (league_id, team))
    old = {row["slot"]: _item_of(row) for row in rows}
    roles = {_item_of(row): row["role"] for row in rows}
    for item in leaving:
        if item not in roles:
            raise MoveError("not_on_roster")

    staying = {slot: item for slot, item in old.items() if item not in leaving}
    newcomers = [(item, arriving_roles[item]) for item in arriving]

    # Leave everybody where he is if that works. Rearrange only when it does not.
    empty_slots = [slot for slot in slots if slot["slot"] not in staying]
    placed = fit(empty_slots, newcomers)
    if placed is not None:
        new = {**staying, **placed}
    else:
        new = fit(slots, [(item, roles[item]) for item in staying.values()] + newcomers)
    if new is None:
        raise MoveError("no_slot")
    return {"old": old, "new": new, "roles": {**roles, **dict(newcomers)}}


def _close_spot(league_id, team, slot, last_day):
    """The spot ends on last_day. One that had not started by then never counted, so it is deleted."""
    db.query("""DELETE FROM roster_spots
                WHERE league_id = ? AND fantasy_team_id = ? AND slot = ? AND to_date IS NULL AND from_date > ?""",
             (league_id, team, slot, last_day))
    db.query("""UPDATE roster_spots SET to_date = ?
                WHERE league_id = ? AND fantasy_team_id = ? AND slot = ? AND to_date IS NULL""",
             (last_day, league_id, team, slot))


def _open_spot(league_id, team, slot, item, role, first_day, how):
    try:
        db.query("""INSERT INTO roster_spots
                        (league_id, fantasy_team_id, slot, player_id, pro_team_id, role, from_date, how)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                 (league_id, team, slot, *_columns(item), role, first_day, how))
    except sqlite3.IntegrityError as error:
        # The database is the judge of who owns whom, so two people clicking at once cannot both win.
        if "already owned" in str(error) or "UNIQUE" in str(error):
            raise MoveError("already_owned") from error
        raise


# ── Days and time zones ──────────────────────────────────────────────────────

def match_date(starts_at, zone):
    """The day a series belongs to: the local day it starts, however late it ends."""
    moment = datetime.fromisoformat(starts_at.replace("Z", "+00:00"))
    return str(moment.astimezone(ZoneInfo(zone)).date())


def effective_day(league_id, now):
    """First day a move made now counts: today, or tomorrow if a series has already started today.

    A series has started when its time has come, or when the source says so: it can begin early, and
    an uploaded result may have no time at all.
    """
    days = []
    for competition in db.query("""SELECT c.id, c.time_zone FROM league_competitions lc
                                   JOIN competitions c ON c.id = lc.competition_id
                                   WHERE lc.league_id = ?""", (league_id,)):
        today = match_date(now, competition["time_zone"])
        begun = db.one("""SELECT 1 FROM pro_series
                          WHERE competition_id = ? AND match_date = ? AND state <> 'cancelled'
                            AND (starts_at <= ? OR state IN ('live', 'finished'))""",
                       (competition["id"], today, now))
        tomorrow = str(date.fromisoformat(today) + timedelta(days=1))
        days.append(tomorrow if begun else today)
    return max(days)


# ── End of the draft, and putting mistakes right ─────────────────────────────

def finish_draft(league_id, draft_id, slots, now):
    """Called by the last pick, inside its transaction: rosters, waiver order and league status together.

    Everybody gets the role he was drafted for. The pool may have changed since: a player can be benched
    or change role during the draft, and that must not undo a pick or stop the last one.
    """
    with db.transaction():
        picks, roles = {}, {}
        for row in db.query("SELECT * FROM draft_selections WHERE league_id = ? AND draft_id = ? ORDER BY turn_no",
                            (league_id, draft_id)):
            picks.setdefault(row["team_id"], []).append(_item_of(row))
            roles[_item_of(row)] = row["role"]
        changes = {team: ([], items) for team, items in picks.items()}
        _save(league_id, slots, changes, roles, effective_day(league_id, now), "draft")

        # Last to pick is first in the waiver order.
        seats = db.query("SELECT team_id FROM draft_teams WHERE league_id = ? AND draft_id = ? ORDER BY seat DESC",
                         (league_id, draft_id))
        for rank, seat in enumerate(seats, 1):
            db.query("UPDATE fantasy_teams SET waiver_rank = ? WHERE league_id = ? AND id = ?",
                     (rank, league_id, seat["team_id"]))
        db.query("UPDATE leagues SET status = 'active' WHERE id = ? AND status = 'drafting'", (league_id,))


def correct(league_id, slots, changes, user_id, why, now):
    """Commissioner only. Puts rosters right as if the draft had ended that way.

    That is possible until the first series that would count for those rosters has started.
    After that it is an ordinary change: it counts from the next free day.
    """
    if not why.strip():
        raise MoveError("say_why")
    with db.transaction():
        first_day = db.one("SELECT MIN(from_date) FROM roster_spots WHERE league_id = ?", (league_id,))[0]
        begun = db.one("""SELECT 1 FROM league_competitions lc
                          JOIN pro_series s ON s.competition_id = lc.competition_id
                          WHERE lc.league_id = ? AND s.match_date >= ? AND s.state <> 'cancelled'
                            AND (s.starts_at <= ? OR s.state IN ('live', 'finished'))""",
                       (league_id, first_day, now))
        effective = effective_day(league_id, now) if begun or not first_day else first_day
        change(league_id, slots, changes, effective, "commissioner")
        db.query("""INSERT INTO league_log (league_id, at, user_id, action, message)
                    VALUES (?, ?, ?, 'roster_corrected', ?)""",
                 (league_id, now, user_id, f"Rosters corrected: {why.strip()}"))
        for team_id, (_, arrives) in changes.items():
            for item in arrives:
                _end_waiver(league_id, item, team_id, now)


def _end_waiver(league_id, item, new_team, now):
    """Somebody who has a team now can't be claimed any more. Whoever had a claim in for them is told."""
    waiver = stored.open_waiver(league_id, item)
    if waiver is None:
        return
    stored.end_waiver(league_id, waiver["id"], "cleared")
    name = stored.names([item])[item]
    for move in stored.open_moves(league_id, "waiting"):
        if move["waiver_id"] != waiver["id"]:
            continue
        if move["fantasy_team_id"] == new_team:
            reason = f"The league's admin put {name} on your team."
            text = f"Your claim isn't needed any more. {reason}"
        else:
            reason = f"The league's admin gave {name} to another team."
            text = f"Your claim can't go ahead. {reason}"
        stored.resolve_move(league_id, move["id"], "failed", reason, now)
        notify.send(stored.people_of(league_id, move["fantasy_team_id"]), league_id, "move", text, f"/l/{league_id}/moves")
