"""The draft engine. The server owns the clock; browsers only show it.

Four rules that everything here serves:
  * Nothing is drafted for anybody before their time is up.
  * Anyone in the room always gets the full clock. Only somebody who is away can get the short countdown.
  * What a manager was told is saved is what gets used: their selection, then their list in order,
    then the best projected player.
  * Every change takes the database lock first and only then looks whose turn it is.

Times are whole milliseconds. `now` can be left out; then it is the current moment.
Nothing is kept in memory between two calls, so a restart in the middle of a draft loses nothing.

The rest of the draft: draft_board.py (who may take whom), draft_mock.py (practice),
draft_clock.py (the thread that calls tick_all), draft_text.py (the sentences people read).
"""

import json
import logging
import random
import uuid
from collections import namedtuple
from datetime import datetime, timedelta, timezone

import clock
from database import connection as db
from services import matchups, notify, projections, rosters, rules
from services.draft_board import (Board, DraftError, can_finish, columns, count_roles, get_draft,
                                  get_list, get_seat, get_seats, item_of, key_of, name_of, pool)

GRACE_MS = 1500          # a tap that arrives just after 0:00 still counts
GAP_MS = 5000            # a longer silence of the clock means the server was down, so no time was used up
AWAY_MS = 30_000         # not heard from for this long, on any device = not in the room
SEEN_EVERY_MS = 5000     # while somebody stays in the room, write that down only this often
RESUME_MS = 10_000       # after a pause there is always at least this much time
BOT_MS = 1000            # bots exist only in practice drafts. The allowance above comes on top
NOBODY_MS = 5000         # a team that nobody runs yet. Waiting longer would help no one

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


# ── Time ─────────────────────────────────────────────────────────────────────

def now_ms(now=None):
    """`now` if it was given, otherwise the current moment."""
    return (clock.now_utc() - EPOCH) // timedelta(milliseconds=1) if now is None else now


def as_text(ms):
    """'2027-01-13T10:00:00Z', the way the other tables store a moment."""
    return (EPOCH + timedelta(milliseconds=ms)).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_here(seat, now):
    # The stored moment can be up to SEEN_EVERY_MS too old, see seen(). That must not count against them.
    return seat["last_seen_ms"] is not None and now - seat["last_seen_ms"] <= AWAY_MS + SEEN_EVERY_MS


def _full_clock(draft):
    """The normal time for one pick, or None if this draft has no clock."""
    return draft["pick_seconds"] * 1000 if draft["pick_seconds"] else None


def _too_late(draft, now):
    """Is the time for this pick up, including the short allowance?"""
    return draft["deadline_ms"] is not None and now > draft["deadline_ms"] + GRACE_MS


# ── Small steps used below ───────────────────────────────────────────────────

def log(league_id, draft_id, kind, now, user_id=None, **detail):
    """Write down what happened and raise the version, which is how browsers notice a change.

    Everybody in the league reads these events, so never put a list or an unconfirmed choice in here.
    """
    db.query("UPDATE drafts SET version = version + 1 WHERE league_id = ? AND id = ?", (league_id, draft_id))
    version = get_draft(league_id, draft_id)["version"]
    db.query("""INSERT INTO draft_events (league_id, draft_id, version, at_ms, kind, by_user, detail)
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
             (league_id, draft_id, version, now, kind, user_id, json.dumps(detail)))


def _tell_his_devices(league_id, draft_id, team_id):
    """Something private changed (their list, their selection). Only their own pages look at this number."""
    db.query("UPDATE draft_teams SET my_version = my_version + 1 WHERE league_id = ? AND draft_id = ? AND team_id = ?",
             (league_id, draft_id, team_id))


def _team_on_clock(league_id, draft):
    """The team whose turn it is, or None after the last pick."""
    turn = db.one("SELECT team_id FROM draft_turns WHERE league_id = ? AND draft_id = ? AND turn_no = ?",
                  (league_id, draft["id"], draft["turn_no"]))
    return turn["team_id"] if turn else None


def _clear_selections(league_id, draft_id, team_id=None):
    """Forget what this team had selected, or everybody if the turns have moved.

    choice_no goes up as well. So a tap from before this moment is an old one, even if an undo brings the same
    turn back.
    """
    db.query("""UPDATE draft_teams SET chosen_player_id = NULL, chosen_pro_team_id = NULL, choice_page = NULL,
                       choice_tap = NULL, choice_no = choice_no + 1, my_version = my_version + 1
                WHERE league_id = ? AND draft_id = ? AND (team_id = ? OR ? IS NULL)""",
             (league_id, draft_id, team_id, team_id))


# ── The clock ────────────────────────────────────────────────────────────────

def _open_turn(league_id, draft_id, now):
    """Start the clock for the team that is up now."""
    draft = get_draft(league_id, draft_id)
    seat = get_seat(league_id, draft_id, _team_on_clock(league_id, draft))
    full, countdown = _full_clock(draft), 0
    if seat["is_bot"]:
        length = BOT_MS
    elif _nobody_runs(league_id, seat["team_id"]):       # also without a clock, or the draft would wait for ever
        length = min(NOBODY_MS, full or NOBODY_MS)
    elif seat["autopick"] and not is_here(seat, now):
        short = json.loads(draft["setup_json"])["draft"]["autopick_countdown"] * 1000
        length, countdown = min(short, full or short), 1
    else:
        length = full
    db.query("UPDATE drafts SET deadline_ms = ?, is_countdown = ? WHERE league_id = ? AND id = ?",
             (now + length if length else None, countdown, league_id, draft_id))
    if draft["kind"] == "real" and not seat["autopick"] and not is_here(seat, now):
        _tell(league_id, [seat["team_id"]], "It's your turn in the draft.", f"turn:{draft_id}:{draft['turn_no']}")


def _nobody_runs(league_id, team_id):
    return db.one("SELECT 1 FROM league_members WHERE league_id = ? AND fantasy_team_id = ?", (league_id, team_id)) is None


def _tell(league_id, team_ids, text, key):
    """A message to the managers of these teams, for those who are not in the room."""
    people = [row["user_id"] for row in db.query("SELECT * FROM league_members WHERE league_id = ?", (league_id,))
              if row["fantasy_team_id"] in team_ids]
    notify.send_once(people, league_id, "draft", text, f"/l/{league_id}/draft", key)


def _catch_up(league_id, draft_id, now):
    """The first step of every change. If the server was down, give the lost time back.
    Returns the draft as it is now."""
    draft = get_draft(league_id, draft_id)
    if draft["status"] != "running" or draft["tick_ms"] is None or now - draft["tick_ms"] <= GAP_MS:
        return draft
    gap = now - draft["tick_ms"]
    db.query("UPDATE drafts SET deadline_ms = deadline_ms + ?, tick_ms = ? WHERE league_id = ? AND id = ?",
             (gap, now, league_id, draft_id))
    log(league_id, draft_id, "server_was_down", now, seconds=gap // 1000)
    return get_draft(league_id, draft_id)


def tick_all(now=None):
    """Once a second, by draft_clock.py. An error in one draft must not stop the clocks of the others."""
    # A league that is over is read-only. A practice draft that was left open in it simply stands still.
    for draft in db.query("""SELECT league_id, id FROM drafts WHERE status = 'running'  -- all leagues
                             AND league_id NOT IN (SELECT id FROM leagues WHERE status = 'complete')"""):
        try:
            tick(draft["league_id"], draft["id"], now)
        except Exception:
            logging.exception("The clock of draft %s failed", draft["id"])


def tick(league_id, draft_id, now=None):
    """The only code that drafts for somebody. Returns True if it did.

    Two clocks at the same moment do no harm: the second one waits for the lock and then finds
    a new turn with time left.
    """
    try:
        with db.transaction():
            now = now_ms(now)                            # after waiting for the lock, not before
            draft = _catch_up(league_id, draft_id, now)
            if draft["status"] != "running":
                return False
            db.query("UPDATE drafts SET tick_ms = ? WHERE league_id = ? AND id = ?", (now, league_id, draft_id))
            if not _too_late(draft, now):
                return False
            _draft_the_suggestion(league_id, draft, now)
            return True
    except DraftError as error:
        # The pick cannot be made, for example because a player has left the competition since the
        # draft began. Trying again every second would not help, so stop and let a person look.
        _stop(league_id, draft_id, str(error), now)
        return False


def _draft_the_suggestion(league_id, draft, now):
    team_id = _team_on_clock(league_id, draft)
    seat = get_seat(league_id, draft["id"], team_id)
    board = Board(league_id, draft)
    suggestion = board.suggestion(team_id)
    if suggestion is None:
        raise DraftError("nobody_fits")

    if seat["is_bot"]:
        # One of the three best, so that not every practice draft is the same.
        item = random.choice(board.best_who_fit(team_id, 3))
        _take(league_id, draft, team_id, item, "bot", None, str(uuid.uuid4()), now, "bot_pick")
        return

    # A turn counts as missed only if they were away. In the room, or with somebody selected, it does not.
    # Nobody can miss a turn of a team that nobody runs: whoever takes it over later starts with a clean sheet.
    without_manager = _nobody_runs(league_id, team_id)
    if suggestion["source"] != "chosen" and not is_here(seat, now) and not without_manager:
        _count_miss(league_id, draft, team_id)
    list_used_up = suggestion["source"] == "auto" and bool(get_list(league_id, draft["id"], team_id))
    _take(league_id, draft, team_id, suggestion["item"], suggestion["source"], None, str(uuid.uuid4()), now,
          "autopick", place=suggestion["place"], list_used_up=list_used_up, deadline=draft["deadline_ms"],
          without_manager=without_manager)


def _count_miss(league_id, draft, team_id):
    """After a few missed turns in a row (a league rule, 0 = never) they get the short countdown."""
    limit = json.loads(draft["setup_json"])["draft"]["misses_before_autopick"]
    db.query("UPDATE draft_teams SET misses = misses + 1 WHERE league_id = ? AND draft_id = ? AND team_id = ?",
             (league_id, draft["id"], team_id))
    if limit and get_seat(league_id, draft["id"], team_id)["misses"] >= limit:
        db.query("UPDATE draft_teams SET autopick = 1 WHERE league_id = ? AND draft_id = ? AND team_id = ?",
                 (league_id, draft["id"], team_id))


def _stop(league_id, draft_id, reason, now):
    with db.transaction():
        if get_draft(league_id, draft_id)["status"] == "running":
            _set_paused(league_id, draft_id, now)
            log(league_id, draft_id, "stopped", now, reason=reason)


# ── Picks ────────────────────────────────────────────────────────────────────

def _take(league_id, draft, team_id, item, source, user_id, token, now, kind, **detail):
    """Write one pick and open the next turn. The caller has checked that it is allowed."""
    draft_id = draft["id"]
    role = pool(league_id)[item]
    db.query("""INSERT INTO draft_selections (league_id, draft_id, turn_no, team_id, player_id, pro_team_id,
                                              role, source, made_by, made_ms, token)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
             (league_id, draft_id, draft["turn_no"], team_id, *columns(item), role, source, user_id, now, token))
    _clear_selections(league_id, draft_id, team_id)
    log(league_id, draft_id, kind, now, user_id, turn=draft["turn_no"], team=team_id, item=item,
        name=name_of(item), role=role, source=source, **detail)

    db.query("UPDATE drafts SET turn_no = turn_no + 1, deadline_ms = NULL, is_countdown = 0 WHERE league_id = ? AND id = ?",
             (league_id, draft_id))
    if _team_on_clock(league_id, get_draft(league_id, draft_id)):
        _open_turn(league_id, draft_id, now)
    else:
        _finish(league_id, draft, now)


def _finish(league_id, draft, now):
    """After the last pick, in the same transaction: either the pick and all rosters are saved, or neither."""
    db.query("UPDATE drafts SET status = 'complete', paused_ms = NULL WHERE league_id = ? AND id = ?",
             (league_id, draft["id"]))
    if draft["kind"] == "real":                          # a practice draft changes nothing outside the draft tables
        slots = json.loads(draft["setup_json"])["slots"]
        try:
            rosters.finish_draft(league_id, draft["id"], slots, as_text(now))
        except rosters.MoveError as error:
            raise DraftError("cannot_finish") from error
        matchups.draw_or_tell(league_id)
    log(league_id, draft["id"], "complete", now)


# ── Which tap is the newer one? ──────────────────────────────────────────────
#
# Requests can overtake each other. A manager taps A, the network holds that back, they tap B and read "Saved", and
# then A arrives after all. Without a rule A would replace B, and in the last second A would be drafted.
#
# The time of a tap is no help, because the clocks of two devices are never quite the same. So the server counts
# the changes of a team's choice (choice_no), and each tap, also Lock in, says three things:
#     page   = which open page it comes from. Every page makes up its own name when it is loaded, so two tabs, two
#              devices and the page after a reload are all different pages.
#     number = 1, 2, 3, ... the taps on that page.
#     knows  = the choice_no that this page had last heard of when the tap was made.
#
# A tap is newer than what is saved in two cases only:
#   1. The page knew what is saved, or more. So the person changed it on purpose, from whatever device.
#   2. What is saved came from this very page, with an earlier tap (or the same one, sent once more).
# Everything else is refused, and the answer shows what counts now. Sometimes nobody can say which tap was first:
# one on the phone and one on the laptop, neither of which had heard of the other. Then the first to arrive stays,
# because it may have been shown as "Saved" already, and that is a promise. The other page says that its tap was
# not saved, and one more tap there counts, because by then it knows.

Tap = namedtuple("Tap", "page number knows")


def _is_older(seat, tap):
    if tap is None:                                      # not from a page: made here and now
        return False
    if tap.knows >= seat["choice_no"]:                   # case 1
        return False
    return tap.page != seat["choice_page"] or tap.number < seat["choice_tap"]                # case 2


def _my_turn(league_id, draft_id, turn, team_id, tap, now):
    """The draft, if this team may act on this turn right now, and this tap is not an old one. Otherwise a DraftError."""
    draft = _catch_up(league_id, draft_id, now)
    if draft["status"] not in ("running", "paused"):
        raise DraftError(draft["status"])
    if draft["turn_no"] != turn or _too_late(draft, now):
        raise DraftError("turn_passed")
    if _team_on_clock(league_id, draft) != team_id:
        raise DraftError("not_your_turn")
    if _is_older(get_seat(league_id, draft_id, team_id), tap):
        raise DraftError("older_choice")
    if draft["status"] == "paused":                      # the last question: a page sends its tap again after a pause,
        raise DraftError("paused")                       # but an old one is old for good
    return draft


def _already_done(league_id, draft_id, team_id, token):
    """Has this very tap been counted before? Then its answer got lost on the way and the page asks again."""
    return db.one("""SELECT 1 FROM draft_selections
                     WHERE league_id = ? AND draft_id = ? AND team_id = ? AND token = ?""",
                  (league_id, draft_id, team_id, token)) is not None


def pick(league_id, draft_id, turn, team_id, item, token, user_id=None, now=None, tap=None):
    """Lock in. `team_id` is always the signed-in manager's own team, also for the commissioner.

    turn  = the turn the page was showing, so a late tap cannot land on the next one.
    token = made up by the page for this tap. Sending the same tap twice makes one pick.
    tap   = see Tap. A Lock in that arrives after a newer choice was saved drafts nobody.
    """
    token = f"{team_id}:{token}"
    arrived = now_ms(now)                                # a tap must not become late by waiting for the lock
    with db.transaction():
        if _already_done(league_id, draft_id, team_id, token):
            return "already_done"
        draft = _my_turn(league_id, draft_id, turn, team_id, tap, arrived)
        reason = Board(league_id, draft).why_not(team_id, item)
        if reason:
            raise DraftError(reason)
        db.query("""UPDATE draft_teams SET misses = 0, autopick = 0, last_seen_ms = ?
                    WHERE league_id = ? AND draft_id = ? AND team_id = ?""", (arrived, league_id, draft_id, team_id))
        # The next manager's clock starts now, not when this tap arrived.
        _take(league_id, draft, team_id, item, "manual", user_id, token, now_ms(now), "pick")
    return "ok"


def choose(league_id, draft_id, turn, team_id, item, now=None, tap=None):
    """Select a player on your turn, without locking in. item=None clears the selection.

    It is saved at once and used if time runs out. The page may write "Saved" only after this has
    answered. It need not wait for that with the next tap: see Tap for what happens if they overtake each other.
    """
    arrived = now_ms(now)
    with db.transaction():
        draft = _my_turn(league_id, draft_id, turn, team_id, tap, arrived)
        seat = get_seat(league_id, draft_id, team_id)
        if tap and (tap.page, tap.number) == (seat["choice_page"], seat["choice_tap"]):
            return                                       # saved before. Only the answer had got lost
        reason = Board(league_id, draft).why_not(team_id, item) if item else None
        if reason:
            raise DraftError(reason)
        page, number = (tap.page, tap.number) if tap else (None, None)
        db.query("""UPDATE draft_teams SET chosen_player_id = ?, chosen_pro_team_id = ?, choice_page = ?, choice_tap = ?,
                           choice_no = choice_no + 1
                    WHERE league_id = ? AND draft_id = ? AND team_id = ?""",
                 (*columns(item), page, number, league_id, draft_id, team_id))
        _tell_his_devices(league_id, draft_id, team_id)
        i_am_here(league_id, draft_id, team_id, arrived)


def set_queue(league_id, draft_id, team_id, items, before, now=None, in_the_room=True, list_no=None):
    """Replace the whole wish list. Any time until the draft is over, also when it is not your turn.

    before = the list the page was showing. If another device has changed it since, nothing is saved,
             so an old page can never overwrite a newer list.
    list_no = how often the list had changed when the page showed it. `before` alone is not enough: put somebody on
             the list, take them off again, and it looks as it did at first. Then the first message once more,
             late, would put them back.
    in_the_room = False for the Players page. The list counts at once, but whoever saves it there does not see
             the draft. They are still away, so a short countdown goes on and the others don't wait for them.
    Returns the entries that were not saved, each with the reason: [(item, 'twice'), ...]
    """
    items = [tuple(item) for item in items]
    with db.transaction():
        draft = get_draft(league_id, draft_id)
        if draft["status"] in ("complete", "cancelled"):
            raise DraftError(draft["status"])
        seat = get_seat(league_id, draft_id, team_id)    # refuses a team that joined after kick-off
        known, good, problems = pool(league_id), [], []
        for item in items:
            if item in good:
                problems.append((item, "twice"))
            elif item not in known:
                problems.append((item, "not_available"))
            else:
                good.append(item)

        saved = get_list(league_id, draft_id, team_id)
        if saved != good:                                # equal = the same change sent again, nothing to do
            if saved != [tuple(item) for item in before] or (list_no is not None and list_no != seat["list_no"]):
                raise DraftError("changed_on_another_device")
            _write_list(league_id, draft_id, team_id, good)
            _tell_his_devices(league_id, draft_id, team_id)
        if in_the_room:
            i_am_here(league_id, draft_id, team_id, now)
    return problems


def _write_list(league_id, draft_id, team_id, items):
    db.query("UPDATE draft_teams SET list_no = list_no + 1 WHERE league_id = ? AND draft_id = ? AND team_id = ?",
             (league_id, draft_id, team_id))
    db.query("DELETE FROM draft_queue_items WHERE league_id = ? AND draft_id = ? AND team_id = ?",
             (league_id, draft_id, team_id))
    for position, item in enumerate(items, 1):
        db.query("""INSERT INTO draft_queue_items (league_id, draft_id, team_id, position, player_id, pro_team_id)
                    VALUES (?, ?, ?, ?, ?, ?)""", (league_id, draft_id, team_id, position, *columns(item)))


# ── Being in the room ────────────────────────────────────────────────────────

def seen(league_id, draft_id, team_id, now=None):
    """Called each time a page asks for news. That is how the engine knows who is in the room."""
    now = now_ms(now)
    with db.reading():
        if get_draft(league_id, draft_id)["status"] in ("complete", "cancelled") or _season_is_over(league_id):
            return
        try:
            seat = get_seat(league_id, draft_id, team_id)
        except DraftError:                               # they only watch: their team joined after the draft
            return
    if not is_here(seat, now):
        i_am_here(league_id, draft_id, team_id, now)
    elif now - seat["last_seen_ms"] >= SEEN_EVERY_MS:
        db.query("UPDATE draft_teams SET last_seen_ms = ? WHERE league_id = ? AND draft_id = ? AND team_id = ?",
                 (now, league_id, draft_id, team_id))


def i_am_here(league_id, draft_id, team_id, now=None):
    """Coming into the room, coming back after a lost connection, or touching anything.

    It switches autopick off. If their short countdown is running, they get the full clock instead.
    In the lobby autopick stays on: "I can't make it" must survive a look at the lobby.
    """
    now = now_ms(now)
    with db.transaction():
        draft = _catch_up(league_id, draft_id, now)
        db.query("UPDATE draft_teams SET last_seen_ms = ? WHERE league_id = ? AND draft_id = ? AND team_id = ?",
                 (now, league_id, draft_id, team_id))
        if draft["status"] in ("running", "paused"):
            _end_autopick(league_id, draft, team_id, now, "back")


def _end_autopick(league_id, draft, team_id, now, event, user_id=None):
    """Autopick off, missed turns forgotten, and the full clock if their countdown is running."""
    seat = get_seat(league_id, draft["id"], team_id)
    his_countdown = (draft["is_countdown"] and _team_on_clock(league_id, draft) == team_id
                     and not _too_late(draft, now))
    if seat["autopick"] or seat["misses"]:
        db.query("UPDATE draft_teams SET autopick = 0, misses = 0 WHERE league_id = ? AND draft_id = ? AND team_id = ?",
                 (league_id, draft["id"], team_id))
    if his_countdown:
        # is_countdown goes to 0, so this can happen only once in a turn and nobody can stretch the clock.
        full = _full_clock(draft)
        running = draft["status"] == "running"
        db.query("UPDATE drafts SET is_countdown = 0, deadline_ms = ?, paused_ms = ? WHERE league_id = ? AND id = ?",
                 (now + full if running and full else None, None if running else full, league_id, draft["id"]))
    if seat["autopick"] or his_countdown:
        log(league_id, draft["id"], event, now, user_id, team=team_id)


def autopick(league_id, draft_id, team_id, on, user_id=None, now=None):
    """"I can't make it, use my list", or the commissioner switches it for somebody.

    It counts from their next turn, never the one that is running, and only while they are away.
    """
    now = now_ms(now)
    with db.transaction():
        draft = _catch_up(league_id, draft_id, now)
        if draft["status"] in ("complete", "cancelled"):
            raise DraftError(draft["status"])
        if not on:
            _end_autopick(league_id, draft, team_id, now, "autopick_off", user_id)
        elif not get_seat(league_id, draft_id, team_id)["autopick"]:
            db.query("UPDATE draft_teams SET autopick = 1 WHERE league_id = ? AND draft_id = ? AND team_id = ?",
                     (league_id, draft_id, team_id))
            log(league_id, draft_id, "autopick_on", now, user_id, team=team_id)


def ready(league_id, draft_id, team_id, on, now=None):
    """The tick mark in the lobby. It changes nothing in the draft itself."""
    with db.transaction():
        if get_draft(league_id, draft_id)["status"] != "lobby":
            raise DraftError("already_started")
        get_seat(league_id, draft_id, team_id)           # refuses a team without a seat
        db.query("UPDATE draft_teams SET ready = ? WHERE league_id = ? AND draft_id = ? AND team_id = ?",
                 (int(on), league_id, draft_id, team_id))
        log(league_id, draft_id, "ready" if on else "not_ready", now_ms(now), team=team_id)


# ── The lobby ────────────────────────────────────────────────────────────────

def real_draft(league_id):
    """The league's one real draft, or None."""
    return db.one("SELECT * FROM drafts WHERE league_id = ? AND kind = 'real' AND status <> 'cancelled'",
                  (league_id,))


def _season_is_over(league_id):
    """Then the league is read-only, and even writing down who is in the room would be an error."""
    return db.one("SELECT status FROM leagues WHERE id = ?", (league_id,))["status"] == "complete"


def open_lobby(league_id, user_id=None):
    """The id of the real draft. It is made the first time somebody asks, and teams that joined
    since then get a seat at the end. Safe to call again and again."""
    with db.transaction():
        draft = real_draft(league_id)
        if draft is None:
            status = db.one("SELECT status FROM leagues WHERE id = ?", (league_id,))["status"]
            if status not in ("setup", "drafting"):
                raise DraftError("season_started")
            db.query("INSERT INTO drafts (league_id, kind, created_by) VALUES (?, 'real', ?)", (league_id, user_id))
            draft = real_draft(league_id)
        if draft["status"] == "lobby" and not _season_is_over(league_id):
            for team_id in teams_without_seat(league_id, draft["id"]):
                add_seat(league_id, draft["id"], team_id)
        return draft["id"]


def teams_without_seat(league_id, draft_id):
    rows = db.query("""SELECT id FROM fantasy_teams
                       WHERE league_id = ? AND id NOT IN (SELECT team_id FROM draft_teams
                                                          WHERE league_id = ? AND draft_id = ?)
                       ORDER BY id""", (league_id, league_id, draft_id))
    return [row["id"] for row in rows]


def add_seat(league_id, draft_id, team_id, is_bot=False):
    last = db.one("SELECT COALESCE(MAX(seat), 0) AS seat FROM draft_teams WHERE league_id = ? AND draft_id = ?",
                  (league_id, draft_id))["seat"]
    db.query("INSERT INTO draft_teams (league_id, draft_id, team_id, seat, is_bot) VALUES (?, ?, ?, ?, ?)",
             (league_id, draft_id, team_id, last + 1, int(is_bot)))
    db.query("UPDATE drafts SET version = version + 1 WHERE league_id = ? AND id = ?", (league_id, draft_id))


def schedule(league_id, starts_at, user_id=None, now=None):
    """Set the date people see in the lobby (UTC text, or None). The commissioner still starts it by hand."""
    with db.transaction():
        draft_id = open_lobby(league_id, user_id)
        if get_draft(league_id, draft_id)["status"] != "lobby":
            raise DraftError("already_started")
        db.query("UPDATE drafts SET scheduled_at = ? WHERE league_id = ? AND id = ?", (starts_at, league_id, draft_id))
        log(league_id, draft_id, "scheduled", now_ms(now), user_id, starts_at=starts_at)


# ── The order ────────────────────────────────────────────────────────────────

def set_order(league_id, draft_id, team_ids, user_id=None, now=None, version=None):
    """In the lobby: every team once, first pick first.
    While paused: one team for each turn still to come. Every team must keep its number of turns.
    version = see _check_page_is_current."""
    now = now_ms(now)
    with db.transaction():
        draft = get_draft(league_id, draft_id)
        _check_page_is_current(league_id, draft_id, version)
        if draft["status"] == "lobby":
            _set_seats(league_id, draft_id, team_ids)
            log(league_id, draft_id, "order", now, user_id, teams=team_ids)
        elif draft["status"] == "paused":
            _set_turns(league_id, draft, team_ids)
            log(league_id, draft_id, "turns_changed", now, user_id)
        else:
            raise DraftError("pause_first" if draft["status"] == "running" else draft["status"])


def _set_seats(league_id, draft_id, team_ids):
    if sorted(team_ids) != sorted(seat["team_id"] for seat in get_seats(league_id, draft_id)):
        raise DraftError("wrong_teams")
    # Two teams cannot have the same seat, not even for a moment, so everybody stands up first.
    db.query("UPDATE draft_teams SET seat = -seat WHERE league_id = ? AND draft_id = ?", (league_id, draft_id))
    for number, team_id in enumerate(team_ids, 1):
        db.query("UPDATE draft_teams SET seat = ? WHERE league_id = ? AND draft_id = ? AND team_id = ?",
                 (number, league_id, draft_id, team_id))


def _set_turns(league_id, draft, team_ids):
    rows = db.query("""SELECT turn_no, team_id FROM draft_turns
                       WHERE league_id = ? AND draft_id = ? AND turn_no >= ? ORDER BY turn_no""",
                    (league_id, draft["id"], draft["turn_no"]))
    if sorted(team_ids) != sorted(row["team_id"] for row in rows):
        raise DraftError("wrong_teams")
    for row, team_id in zip(rows, team_ids):
        db.query("UPDATE draft_turns SET team_id = ? WHERE league_id = ? AND draft_id = ? AND turn_no = ?",
                 (team_id, league_id, draft["id"], row["turn_no"]))
    if team_ids[0] != rows[0]["team_id"]:                # somebody else is up now: a full clock for them
        _clear_selections(league_id, draft["id"])
        db.query("UPDATE drafts SET is_countdown = 0, paused_ms = ? WHERE league_id = ? AND id = ?",
                 (_full_clock(draft), league_id, draft["id"]))


def draw_order(league_id, draft_id, how, user_id=None, now=None, version=None):
    """Set the order in the lobby: how = 'random' or 'reverse_last_season'. Everybody sees the result.
    version = see _check_page_is_current. Without it a second copy of the message would draw once more."""
    with db.transaction():
        if get_draft(league_id, draft_id)["status"] != "lobby":
            raise DraftError("already_started")
        team_ids = [seat["team_id"] for seat in get_seats(league_id, draft_id)]
        if how == "random":
            random.shuffle(team_ids)
        elif how == "reverse_last_season":
            team_ids = _reverse_last_season(league_id, team_ids)
        else:
            raise DraftError("bad_request")
        set_order(league_id, draft_id, team_ids, user_id, now, version)
    return team_ids


def _reverse_last_season(league_id, team_ids):
    """Last in last season's table picks first. Managers who were not there pick after the others."""
    last_season = db.one("SELECT previous_league_id FROM leagues WHERE id = ?", (league_id,))["previous_league_id"]
    if last_season is None:
        raise DraftError("no_last_season")
    place = {team["team_id"]: number for number, team in enumerate(matchups.standings(last_season), 1)}

    # A team has a new id each season. The manager is what connects the two.
    old_team = {row["user_id"]: row["fantasy_team_id"] for row in
                db.query("SELECT user_id, fantasy_team_id FROM league_members WHERE league_id = ?", (last_season,))}
    old_place = {row["fantasy_team_id"]: place.get(old_team.get(row["user_id"]), 0) for row in
                 db.query("SELECT user_id, fantasy_team_id FROM league_members WHERE league_id = ?", (league_id,))}
    return sorted(team_ids, key=lambda team_id: -old_place.get(team_id, 0))


def order_is_set(league_id, draft_id):
    return db.one("SELECT 1 FROM draft_events WHERE league_id = ? AND draft_id = ? AND kind = 'order'",
                  (league_id, draft_id)) is not None


# ── Kick-off ─────────────────────────────────────────────────────────────────

def projected_points(league_id, now=None):
    """{'player:7': 31.2, ...} for everybody in the pool, under this league's scoring."""
    items = list(pool(league_id))
    if not items:
        return {}
    day = rosters.effective_day(league_id, as_text(now_ms(now)))
    points = projections.for_items(league_id, items, day)
    return {key_of(item): points[item] for item in items if points.get(item) is not None}


def kick_off(league_id, draft_id, points, user_id=None, now=None):
    """Start the draft. points = projected_points(league_id).

    The roster shape, the draft rules and the points are copied into the draft, so nothing can
    shift under it while it runs.
    """
    now = now_ms(now)
    with db.transaction():
        draft = get_draft(league_id, draft_id)
        if draft["status"] != "lobby":
            raise DraftError("already_started")
        if draft["kind"] == "real":
            open_lobby(league_id)                        # a seat for anybody who joined in the last moment
        league_rules = rules.for_day(league_id, "9999-12-31")
        first_pick = league_rules["draft"]["first_pick"]
        if first_pick != "manual" and not order_is_set(league_id, draft_id):
            draw_order(league_id, draft_id, "random" if draft["kind"] == "mock" else first_pick, user_id, now)
        team_ids = [seat["team_id"] for seat in get_seats(league_id, draft_id)]
        if len(team_ids) < 2:
            raise DraftError("not_enough_teams")

        rules.check(league_rules, teams=len(team_ids))
        slots = league_rules["season"]["roster"]
        if not can_finish([[] for _ in team_ids], count_roles(pool(league_id).values()), slots):
            raise DraftError("not_enough_players")
        if draft["kind"] == "real":
            _league_is_drafting(league_id)

        setup = {"slots": slots, "draft": league_rules["draft"], "points": points}
        _write_turns(league_id, draft_id, team_ids, len(slots), league_rules["draft"]["order"])
        db.query("""UPDATE drafts SET status = 'running', turn_no = 1, tick_ms = ?, setup_json = ?, pick_seconds = ?
                    WHERE league_id = ? AND id = ?""",
                 (now, json.dumps(setup), rules.pick_seconds(league_rules), league_id, draft_id))
        _open_turn(league_id, draft_id, now)
        log(league_id, draft_id, "kick_off", now, user_id)
        if draft["kind"] == "real":
            # Whoever is first has just been told that it is their turn, unless their list drafts for them.
            away = [seat["team_id"] for seat in get_seats(league_id, draft_id)
                    if not is_here(seat, now) and (seat["team_id"] != team_ids[0] or seat["autopick"])]
            _tell(league_id, away, "The draft has started.", f"start:{draft_id}")


def _league_is_drafting(league_id):
    """From here on the rules are fixed. The last pick sets the league to 'active'."""
    if db.one("SELECT status FROM leagues WHERE id = ?", (league_id,))["status"] not in ("setup", "drafting"):
        raise DraftError("season_started")
    db.query("UPDATE leagues SET status = 'drafting' WHERE id = ?", (league_id,))


def _write_turns(league_id, draft_id, team_ids, rounds, order):
    """The whole order is written down now, so it can be shown and edited, and any kind of order works."""
    turn = 0
    for round_no in range(1, rounds + 1):
        backwards = order == "snake" and round_no % 2 == 0
        for team_id in reversed(team_ids) if backwards else team_ids:
            turn += 1
            db.query("INSERT INTO draft_turns (league_id, draft_id, turn_no, round_no, team_id) VALUES (?, ?, ?, ?, ?)",
                     (league_id, draft_id, turn, round_no, team_id))


# ── The commissioner ─────────────────────────────────────────────────────────

def _running_or_paused(league_id, draft_id, now):
    draft = _catch_up(league_id, draft_id, now)
    if draft["status"] not in ("running", "paused"):
        raise DraftError(draft["status"])
    return draft


def _set_paused(league_id, draft_id, now):
    """Stop the clock and remember how much time was left."""
    db.query("""UPDATE drafts SET status = 'paused', paused_ms = MAX(0, deadline_ms - ?), deadline_ms = NULL
                WHERE league_id = ? AND id = ?""", (now, league_id, draft_id))


def pause(league_id, draft_id, user_id=None, now=None):
    now = now_ms(now)
    with db.transaction():
        if _running_or_paused(league_id, draft_id, now)["status"] == "running":
            _set_paused(league_id, draft_id, now)
            log(league_id, draft_id, "pause", now, user_id)


def resume(league_id, draft_id, user_id=None, now=None):
    """Carry on with the time that was left, but at least 10 seconds."""
    now = now_ms(now)
    with db.transaction():
        if _running_or_paused(league_id, draft_id, now)["status"] == "paused":
            db.query("""UPDATE drafts SET status = 'running', tick_ms = ?, deadline_ms = ? + MAX(paused_ms, ?),
                               paused_ms = NULL
                        WHERE league_id = ? AND id = ?""", (now, now, RESUME_MS, league_id, draft_id))
            log(league_id, draft_id, "resume", now, user_id)


def _check_page_is_current(league_id, draft_id, version):
    """version = the version of the draft that the commissioner's page was showing when they pressed the button.

    After an undo the same turn comes back. A press that was held up on the way, or the second copy of one, would
    then fit again: it would draft over what the manager has chosen since, or take back a pick that they made anew.
    In the same way an old order would replace a newer one.
    """
    changed = db.one("""SELECT MAX(version) AS version FROM draft_events
                        WHERE league_id = ? AND draft_id = ? AND kind IN ('undo', 'order', 'turns_changed')""",
                     (league_id, draft_id))["version"]
    if version is not None and changed is not None and changed > version:
        raise DraftError("changed_since")


def assign(league_id, draft_id, turn, team_id, item, user_id, token, now=None, version=None):
    """"Assign player": the commissioner picks for the team that is up, running or paused.
    It has its own button and is always written down as their doing.
    version = see _check_page_is_current."""
    token = f"assign:{token}"
    with db.transaction():
        now = now_ms(now)                                # after waiting for the lock: the next clock starts now
        if _already_done(league_id, draft_id, team_id, token):
            return "already_done"
        draft = _running_or_paused(league_id, draft_id, now)
        if draft["turn_no"] != turn:
            raise DraftError("turn_passed")
        if _team_on_clock(league_id, draft) != team_id:
            raise DraftError("not_their_turn")
        _check_page_is_current(league_id, draft_id, version)
        reason = Board(league_id, draft).why_not(team_id, item)
        if reason:
            raise DraftError(reason)
        _take(league_id, draft, team_id, item, "commissioner", user_id, token, now, "assigned")
        if get_draft(league_id, draft_id)["status"] == "paused":
            _set_paused(league_id, draft_id, now)        # stays paused: the next clock starts on resume
    return "ok"


def undo_to(league_id, draft_id, turn, user_id=None, expected_turn=None, now=None, version=None):
    """Take back every pick from `turn` on, and pause.

    expected_turn = the turn the commissioner saw as current. If a pick was made in the meantime they
    would take back more than they meant to, so then nothing happens.
    version = see _check_page_is_current.
    Not possible once a real draft is complete: rosters.correct() is for that.
    """
    now = now_ms(now)
    with db.transaction():
        draft = _running_or_paused(league_id, draft_id, now)
        if expected_turn is not None and draft["turn_no"] != expected_turn:
            raise DraftError("turn_passed")
        _check_page_is_current(league_id, draft_id, version)
        rows = db.query("""SELECT * FROM draft_selections
                           WHERE league_id = ? AND draft_id = ? AND turn_no >= ? ORDER BY turn_no""",
                        (league_id, draft_id, turn))
        if not rows:
            raise DraftError("nothing_to_undo")
        removed = []
        for row in rows:
            item = item_of(row["player_id"], row["pro_team_id"])
            removed.append({"turn": row["turn_no"], "team": row["team_id"], "item": item, "name": name_of(item)})

        db.query("DELETE FROM draft_selections WHERE league_id = ? AND draft_id = ? AND turn_no >= ?",
                 (league_id, draft_id, turn))
        _clear_selections(league_id, draft_id)
        db.query("""UPDATE drafts SET status = 'paused', turn_no = ?, deadline_ms = NULL, is_countdown = 0, paused_ms = ?
                    WHERE league_id = ? AND id = ?""", (rows[0]["turn_no"], _full_clock(draft), league_id, draft_id))
        log(league_id, draft_id, "undo", now, user_id, removed=removed)


def add_time(league_id, draft_id, seconds, user_id=None, now=None):
    """More time for the pick that is running or paused. In a draft without a clock it starts one for this pick."""
    if not 1 <= seconds <= 3600:
        raise DraftError("bad_request")
    now = now_ms(now)
    with db.transaction():
        draft = _running_or_paused(league_id, draft_id, now)
        column = "deadline_ms" if draft["status"] == "running" else "paused_ms"
        start = now if draft["status"] == "running" else 0
        if draft[column] is not None:
            start = max(start, draft[column])
        db.query(f"UPDATE drafts SET {column} = ? WHERE league_id = ? AND id = ?",
                 (start + seconds * 1000, league_id, draft_id))
        log(league_id, draft_id, "more_time", now, user_id, seconds=seconds)


def set_pick_seconds(league_id, draft_id, seconds, user_id=None, now=None):
    """Change the clock from the next pick on. 0 = no clock."""
    if seconds != 0 and not 10 <= seconds <= 86400:
        raise DraftError("bad_request")
    now = now_ms(now)
    with db.transaction():
        _running_or_paused(league_id, draft_id, now)
        db.query("UPDATE drafts SET pick_seconds = ? WHERE league_id = ? AND id = ?",
                 (seconds or None, league_id, draft_id))
        log(league_id, draft_id, "clock_changed", now, user_id, seconds=seconds)


# ── What the page reads ──────────────────────────────────────────────────────

def state(league_id, draft_id, team_id=None, seen=None, seen_mine=None, now=None):
    """One answer for the whole room.

    team_id         = the reader's own team. Only their own list and selection are in the answer.
    seen, seen_mine = the `version` and `mine` the page already has. If nothing changed, the answer
                      is short: the time, the two numbers and who is in the room.
    """
    now = now_ms(now)
    with db.reading():                                   # everything from the same moment
        draft = get_draft(league_id, draft_id)
        seats = get_seats(league_id, draft_id)
        me = next((seat for seat in seats if seat["team_id"] == team_id), None)
        answer = {"now": now, "version": draft["version"], "mine": me["my_version"] if me else None,
                  "here": [seat["team_id"] for seat in seats if is_here(seat, now)]}
        if seen == draft["version"] and seen_mine == answer["mine"]:
            return answer
        answer.update(_public_state(league_id, draft))
        if me:
            answer.update(_private_state(league_id, draft, me))
        return answer


def _public_state(league_id, draft):
    """What everybody in the league may see."""
    answer = {name: draft[name] for name in ("id", "kind", "status", "scheduled_at", "turn_no", "deadline_ms",
                                             "is_countdown", "paused_ms", "pick_seconds")}
    answer["grace_ms"] = GRACE_MS
    answer["slots"] = json.loads(draft["setup_json"]).get("slots", [])
    answer["order_is_set"] = order_is_set(league_id, draft["id"])
    answer["teams"] = [dict(row) for row in db.query(
        """SELECT s.team_id, t.name, s.seat, s.autopick, s.is_bot, s.ready
           FROM draft_teams s JOIN fantasy_teams t ON t.league_id = s.league_id AND t.id = s.team_id
           WHERE s.league_id = ? AND s.draft_id = ? ORDER BY s.seat""", (league_id, draft["id"]))]
    answer["order"] = [row["team_id"] for row in db.query(
        "SELECT team_id FROM draft_turns WHERE league_id = ? AND draft_id = ? ORDER BY turn_no",
        (league_id, draft["id"]))]
    answer["picks"] = [
        {"turn": row["turn_no"], "team": row["team_id"], "item": item_of(row["player_id"], row["pro_team_id"]),
         "role": row["role"], "source": row["source"]}
        for row in db.query("SELECT * FROM draft_selections WHERE league_id = ? AND draft_id = ? ORDER BY turn_no",
                            (league_id, draft["id"]))]
    return answer


def _private_state(league_id, draft, seat):
    """What only this manager may see: their list, their selection, their next pick.

    choice_no = how often their selection has changed. The page sends it back with the next tap, see Tap.
    list_no = the same for their list, see set_queue().
    blocked = {role: reason} for the roles they cannot take now, so the page can grey them out.
    """
    team_id = seat["team_id"]
    wishes = get_list(league_id, draft["id"], team_id)
    if draft["status"] not in ("running", "paused"):
        return {"queue": [{"item": item, "problem": None, "taken_by": None} for item in wishes], "list_no": seat["list_no"]}

    board = Board(league_id, draft)
    reasons = {role: board.why_not_role(team_id, role) for role in sorted(set(board.free.values()))}
    return {
        "chosen": item_of(seat["chosen_player_id"], seat["chosen_pro_team_id"]),
        "choice_no": seat["choice_no"],
        "queue": [{"item": item, "problem": board.why_not(team_id, item), "taken_by": board.owner.get(item)}
                  for item in wishes],
        "list_no": seat["list_no"],
        "suggested": board.suggestion(team_id),
        "blocked": {role: reason for role, reason in reasons.items() if reason},
        "line_up": board.line_up(team_id),
    }


def pool_list(league_id, draft_id):
    """Everybody in the pool with what the page shows about them, best projected first.
    It hardly changes, so the page asks for it once and not every second."""
    draft = get_draft(league_id, draft_id)
    points = json.loads(draft["setup_json"]).get("points")
    if points is None:                                   # the lobby: not frozen yet
        points = projected_points(league_id)
    people = db.query("""SELECT lp.player_id, p.name, lp.role, t.short_name AS pro_team, p.image_url
                         FROM league_players lp
                         JOIN players p ON p.id = lp.player_id
                         JOIN pro_teams t ON t.id = lp.pro_team_id
                         WHERE lp.league_id = ?""", (league_id,))
    teams = db.query("""SELECT lt.pro_team_id, t.name, 'Team' AS role, t.short_name AS pro_team, t.logo_url AS image_url
                        FROM league_pro_teams lt JOIN pro_teams t ON t.id = lt.pro_team_id
                        WHERE lt.league_id = ?""", (league_id,))
    found = []
    for kind, rows in (("player", people), ("team", teams)):
        for row in rows:
            item = (kind, row[0])
            found.append({"item": item, "name": row["name"], "role": row["role"], "pro_team": row["pro_team"],
                          "image_url": row["image_url"], "points": points.get(key_of(item))})
    return sorted(found, key=lambda entry: (-(entry["points"] or 0), entry["item"]))
