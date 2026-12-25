"""Adding, claiming and dropping players.

    request()       a manager asks for something. It happens at once, or it waits:
                      'done'      it has happened
                      'queued'    rosters are locked. It is tried when they open again
                      'waiting'   he is on waivers. The claim is settled together with those of the others
    run_queued()    for the job: the moves that waited for the lock to end
    run_claims()    for the job: the claims that are due

Two or more managers can want the same player. While rosters are open and he is free, the first to ask gets him.
Otherwise the waiver order decides: the team that is first gets its first wish and goes to the back, then it is
the turn of the team that is first now, and so on. With the rule "first come" there are no waivers, and moves
made during the lock are tried in the order in which they were made.

Each function takes the database's write lock before it reads anything. So two clicks at the same moment are
handled one after the other, and the second one sees what the first has done.

An item is ("player", 7) or ("team", 3). `now` is UTC text such as 2027-04-06T22:00:00Z.
"""

import logging
from datetime import datetime, timedelta

from database import connection as db
from database import moves as stored
from services import matchups, notify, rosters, rules
from services.rosters import MoveError

log = logging.getLogger(__name__)

# What a page says for the short code in a MoveError. trades.py uses these too.
WORDS = {
    "not_open": "Players can only be added, dropped and traded between the draft and the end of the season.",
    "nothing_chosen": "Choose somebody first.",
    "same_player": "You chose the same player twice.",
    "already_owned": "Somebody else has that player now.",
    "not_available": "That player can't be added at the moment.",
    "is_yours": "That player is on your team already.",
    "not_on_roster": "That player isn't on the team any more.",
    "no_slot": "There is no free place for that role. Choose somebody else to drop.",
    "in_trade": "A trade with that player has been agreed and is about to go through.",
    "on_waivers": "That player is on waivers now. Put in a claim instead.",
    "too_late": "It is too late for that now.",
    "our_fault": "Something broke on our side.",
    "say_why": "Say why in a few words. Everybody in the league can read it.",
}


def sentence(error):
    """The words for a MoveError."""
    return WORDS.get(str(error), WORDS["our_fault"])


# ── Items in forms and addresses ─────────────────────────────────────────────

def item_code(item):
    """("player", 7) -> "player-7", for a form or an address."""
    return f"{item[0]}-{item[1]}"


def read_item(text):
    """"player-7" -> ("player", 7). None if there is nothing useful in it: it comes from a browser."""
    kind, _, number = (text or "").partition("-")
    if kind in ("player", "team") and number.isascii() and number.isdigit() and len(number) <= 18:
        return (kind, int(number))
    return None


# ── What a manager can ask for ───────────────────────────────────────────────

def request(league_id, team_id, add, drop, user_id, now):
    """Add somebody, drop somebody, or both together. add and drop are items or None.

    Returns {"status": 'done', 'queued' or 'waiting', "move_id": 12}. Raises MoveError if it cannot be done.
    Asking twice for the same thing changes nothing the second time. For somebody you have asked for already,
    it changes who has to go.
    """
    if not add and not drop:
        raise MoveError("nothing_chosen")
    if add == drop:
        raise MoveError("same_player")
    # What was due before this moment goes first, even if the job has not come round yet.
    catch_up(league_id, now)

    with db.transaction():
        _refuse_if_closed(league_id)
        if _has_happened(league_id, team_id, add, drop):
            return {"status": "done", "move_id": None}
        league_rules = rules_now(league_id, now)
        _check(league_id, team_id, add, drop, league_rules)

        waiver = stored.open_waiver(league_id, add) if add else None
        kind = "claim" if waiver else "add" if add else "drop"
        if not waiver and not stored.lock_at(league_id, now):
            _carry_out(league_id, team_id, kind, add, drop, None, league_rules, now)
            move_id = stored.add_move(league_id, team_id, kind, add, drop, None, "done", user_id, now)
            return {"status": "done", "move_id": move_id}

        status = "waiting" if waiver else "queued"
        before = stored.same_open_move(league_id, team_id, add, drop)
        if before:
            stored.change_drop(league_id, before["id"], drop)
            return {"status": before["status"], "move_id": before["id"]}
        move_id = stored.add_move(league_id, team_id, kind, add, drop, waiver["id"] if waiver else None,
                                  status, user_id, now)
        return {"status": status, "move_id": move_id}


def cancel(league_id, team_id, move_id, now, item=None):
    """Take back a move that has not happened yet. Returns how it stands afterwards, for example 'cancelled',
    or 'done' if it was too late. None if this team has no such move.

    item = who the page showed on that line. try_earlier() lets two wishes trade places, so on a page that was
    opened before, the line can stand for somebody else by now. Then nothing is cancelled: 'moved'.
    """
    catch_up(league_id, now)
    with db.transaction():
        move = stored.move(league_id, move_id)
        if move is None or move["fantasy_team_id"] != team_id:
            return None
        if item and item != _shown(move):
            return "moved"
        stored.resolve_move(league_id, move_id, "cancelled", None, now)
        return stored.move(league_id, move_id)["status"]


def _shown(move):
    """Who a line in the list of wishes is about: the player who comes, or for a drop alone the one who goes."""
    return stored.item_in(move, "add_") or stored.item_in(move, "drop_")


def try_earlier(league_id, team_id, move_id, now, item=None):
    """Move one of your own wishes one place up. Returns False if it is not waiting any more.

    item = who the page showed on that line, as in cancel(). After a second tap somebody else stands there, and
    moving that one up would undo the first tap.
    """
    catch_up(league_id, now)
    with db.transaction():
        mine = stored.open_moves_of(league_id, team_id)
        move = next((one for one in mine if one["id"] == move_id), None)
        if move is None:
            return False
        if item and item != _shown(move):
            return True
        if move["status"] == "queued" and rules_now(league_id, now)["waivers"]["mode"] == "first_come":
            return True                                  # whoever asked first goes first, so places cannot be swapped
        above = [one for one in mine if one["status"] == move["status"] and one["id"] < move_id]
        if above:
            stored.change_places(league_id, above[-1], move)
        return True


# ── What the job does ────────────────────────────────────────────────────────

def catch_up(league_id, now):
    """Everything that is due. The job does it every few minutes, and so does every click that depends on it."""
    run_claims(league_id, now)                           # this plays out the queued moves first


def run_queued(league_id, now):
    """For the job: play out the moves that waited for rosters to unlock. Nothing happens the second time."""
    news = []
    with db.transaction():
        if stored.league_status(league_id) != "active":
            return
        queued = stored.open_moves(league_id, "queued")
        if queued and not stored.lock_at(league_id, now):
            league_rules = rules_now(league_id, now)
            in_order = league_rules["waivers"]["mode"] != "first_come"
            news = _settle(league_id, queued, league_rules, now, in_order)
        _start_order_again(league_id, now)
        _tell(league_id, news)


def run_claims(league_id, now):
    """For the job: settle the claims that are due, in waiver order. Nothing happens the second time.

    A claim belongs to one waiver and ends with it, won or lost, so it can never come back weeks later.
    """
    run_queued(league_id, now)                           # those were asked for earlier, and they change the order
    news = []
    with db.transaction():
        if stored.league_status(league_id) != "active":
            return
        league_rules = rules_now(league_id, now)
        if league_rules["waivers"]["mode"] == "weekly_run":
            stored.follow_the_claim_runs(league_id)
        until = due_until(league_id, now)
        if until is None:
            return
        due = stored.waivers_due(league_id, until)
        # After a break there can be several runs to catch up with. The earliest goes first.
        for moment in sorted({waiver["clears_at"] for waiver in due}):
            waiver_ids = {waiver["id"] for waiver in due if waiver["clears_at"] == moment}
            claims = [move for move in stored.open_moves(league_id, "waiting") if move["waiver_id"] in waiver_ids]
            news += _settle(league_id, claims, league_rules, now, in_order=True)
            for waiver_id in waiver_ids:
                stored.end_waiver(league_id, waiver_id, "cleared")       # nobody wanted him: he is free
        stored.claim_runs_done(league_id, until, now)
        _tell(league_id, news)


def due_until(league_id, now):
    """Claims and trades that were due up to this moment can be settled now. None while rosters are locked.

    If the site was down when they were due, they are still settled after the lock as long as no match of
    the week has begun. Nobody can have moved in between, because every click settles them first.
    """
    locked = stored.lock_at(league_id, now)
    if not locked:
        return now
    return None if stored.has_begun(league_id, locked, now) else locked["locks_at"]


def _settle(league_id, moves, league_rules, now, in_order):
    """Try these moves one after the other. One that fails does not stop the rest.
    Returns [(team id, sentence)] for the managers."""
    left, news = list(moves), []
    while left:
        move = left[0]
        if in_order:                                     # read again each time: a winner has gone to the back
            order = stored.waiver_order(league_id)
            move = min(left, key=lambda one: (order.index(one["fantasy_team_id"]), one["id"]))
        left.remove(move)
        news.append((move["fantasy_team_id"], _try(league_id, move, league_rules, now)))
    return news


def _try(league_id, move, league_rules, now):
    """Do one move that was waiting, or write down why it failed. Returns the sentence for the manager."""
    team_id, add, drop = move["fantasy_team_id"], stored.item_in(move, "add_"), stored.item_in(move, "drop_")
    names = stored.names([item for item in (add, drop) if item])
    try:
        with db.transaction():                           # if this fails, only this one move is undone
            _check(league_id, team_id, add, drop, league_rules)
            if move["kind"] == "add" and stored.open_waiver(league_id, add):
                raise MoveError("on_waivers")
            _carry_out(league_id, team_id, move["kind"], add, drop, move["waiver_id"], league_rules, now)
            stored.resolve_move(league_id, move["id"], "done", None, now)
        if not add:
            return f"{names[drop]} has left your team."
        return f"{names[add]} is on your team now." + (f" {names[drop]} has left it." if drop else "")
    except MoveError as error:
        reason = _why_not(league_id, team_id, str(error), add, drop, names)
    except Exception:
        log.exception("Move %s of league %s failed", move["id"], league_id)
        reason = WORDS["our_fault"]
    stored.resolve_move(league_id, move["id"], "failed", reason, now)
    return f"Your {'claim' if move['kind'] == 'claim' else 'move'} for {names[add or drop]} failed. {reason}"


def _why_not(league_id, team_id, code, add, drop, names):
    """Why it failed, with names: "Sam got Ucal first. You still have Calix.\""""
    still_there = drop and stored.owner(league_id, drop) == team_id
    if code == "already_owned":
        owner = stored.owner(league_id, add)
        who = stored.managers(league_id).get(owner) or "Another team"
        return f"{who} got {names[add]} first." + (f" You still have {names[drop]}." if still_there else "")
    if code == "not_on_roster":
        return f"{names[drop]} wasn't on your team any more."
    if code == "not_available":
        return f"{names[add]} can't be added any more."
    if code == "no_slot":
        return "There was no free place for that role."
    return WORDS.get(code, WORDS["our_fault"])


def _start_order_again(league_id, now):
    """Bottom team first again, once a week: after the moves at unlock, and when that week's result is final.

    If the result is late, it is done with the table as it is when the next claim run or lock comes. Waiting
    longer would take away what people have paid for since.
    """
    over = stored.weeks_to_wrap_up(league_id, now)
    if not over:
        return
    last = over[-1]
    if not last["finalised_at"] and not stored.next_week_is_moving(league_id, last["week_no"], now):
        return
    waivers = rules_now(league_id, now)["waivers"]
    if waivers["reset_weekly"] and waivers["mode"] != "first_come":
        table = [team["team_id"] for team in matchups.standings(league_id)]
        stored.save_waiver_order(league_id, table[::-1])
    stored.wrapped_up(league_id, last["week_no"], now)


# ── Doing one move ───────────────────────────────────────────────────────────

def _refuse_if_closed(league_id):
    if stored.league_status(league_id) != "active":
        raise MoveError("not_open")


def rules_now(league_id, now):
    """The rules on the first day a move made now counts."""
    return rules.for_day(league_id, rosters.effective_day(league_id, now))


def _has_happened(league_id, team_id, add, drop):
    """Somebody tapped twice: this is the last thing the team did, and nobody has come back or gone since."""
    last = stored.last_done(league_id, team_id)
    if last is None or (stored.item_in(last, "add_"), stored.item_in(last, "drop_")) != (add, drop):
        return False
    return (not add or stored.owner(league_id, add) == team_id) and (not drop or stored.owner(league_id, drop) != team_id)


def _check(league_id, team_id, add, drop, league_rules):
    """Can this be done as things stand? Raises MoveError if not."""
    if add:
        owner = stored.owner(league_id, add)
        if owner == team_id:
            raise MoveError("is_yours")
        if owner is not None:
            raise MoveError("already_owned")
        if stored.role_in_pool(league_id, add) is None:
            raise MoveError("not_available")
    if drop:
        if stored.owner(league_id, drop) != team_id:
            raise MoveError("not_on_roster")
        if stored.in_agreed_trade(league_id, drop):
            raise MoveError("in_trade")
    if not fits(league_id, team_id, [drop] if drop else [], [add] if add else [], league_rules):
        raise MoveError("no_slot")


def fits(league_id, team_id, leaving, arriving, league_rules):
    """Is there a place for everybody, if these leave and those arrive?"""
    people = [(stored.item_in(row), row["role"]) for row in stored.roster(league_id, team_id)]
    staying = [(item, role) for item, role in people if item not in leaving]
    newcomers = [(item, _role_of(league_id, item)) for item in arriving]
    return rosters.fit(league_rules["season"]["roster"], staying + newcomers) is not None


def _role_of(league_id, item):
    """The role he would play for a new team: the one he has on a roster now, or the one in the pool."""
    owner = stored.owner(league_id, item)
    if owner:
        return next(row["role"] for row in stored.roster(league_id, owner) if stored.item_in(row) == item)
    return stored.role_in_pool(league_id, item)


def _carry_out(league_id, team_id, kind, add, drop, waiver_id, league_rules, now):
    """Change the roster, send whoever left to the waivers, and send the team to the back of the order."""
    first_day = rosters.effective_day(league_id, now)
    change = {team_id: ([drop] if drop else [], [add] if add else [])}
    rosters.change(league_id, league_rules["season"]["roster"], change, first_day, "claim" if kind == "claim" else "add")
    if drop:
        _send_to_waivers(league_id, team_id, drop, league_rules, now)
    if waiver_id:
        stored.end_waiver(league_id, waiver_id, "claimed")
    if costs_place(kind, league_rules):
        order = stored.waiver_order(league_id)
        order.remove(team_id)
        stored.save_waiver_order(league_id, order + [team_id])


def costs_place(kind, league_rules):
    """Does this kind of move send you to the back of the waiver order?"""
    waivers = league_rules["waivers"]
    return kind == "claim" or (kind == "add" and waivers["mode"] != "first_come" and waivers["free_add_costs_place"])


def _send_to_waivers(league_id, team_id, item, league_rules, now):
    """With "first come" he is free at once. Otherwise everybody gets some time to claim him."""
    waivers = league_rules["waivers"]
    if waivers["mode"] == "first_come":
        return
    clears_at = stored.next_claim_run(league_id, now) if waivers["mode"] == "weekly_run" else None
    if clears_at is None:
        # Rolling waivers, or no claim run is planned: the dates may not be known yet.
        clears_at = hours_later(now, waivers["hours"])
    stored.start_waiver(league_id, item, team_id, now, clears_at)


def hours_later(moment, hours):
    """The same kind of text, so many hours on."""
    later = datetime.strptime(moment, "%Y-%m-%dT%H:%M:%SZ") + timedelta(hours=hours)
    return later.strftime("%Y-%m-%dT%H:%M:%SZ")


def _tell(league_id, news):
    """In the same transaction as the moves: if the server stops, either both are saved or neither, and nobody misses
    a message or gets it twice. One that cannot be stored must not stop anything."""
    for team_id, text in news:
        tell(league_id, [team_id], "move", text, f"/l/{league_id}/moves")


def tell(league_id, team_ids, kind, text, url):
    """A message to everybody who runs one of these teams."""
    try:
        people = [user_id for team_id in team_ids for user_id in stored.people_of(league_id, team_id)]
        if people:
            notify.send(people, league_id, kind, text, url)
    except Exception:
        log.exception("A message for league %s was not sent", league_id)


# ── For the pages ────────────────────────────────────────────────────────────

def locked_until(league_id, now):
    """When rosters open again, or None if they are open."""
    locked = stored.lock_at(league_id, now)
    return locked["unlocks_at"] if locked else None


def next_claims(league_id, now):
    """The next weekly claim run, or None if there is none, or claims are not settled weekly."""
    league_rules = rules.for_day(league_id, rosters.effective_day(league_id, now))
    return stored.next_claim_run(league_id, now) if league_rules["waivers"]["mode"] == "weekly_run" else None


def situation(league_id, now):
    """How things stand, for the top of a page. None before the draft and after the season.

    locked_until   when rosters open again, or None if they are open
    locks_at       when they lock next, or None if that is not known, or never happens
    claims_at      the next weekly claim run, or None
    counts_from    the first day on which a move made now scores. Not today if a match of today has begun
    mode           the rule for dropped players: weekly_run, rolling or first_come
    rules          all rules that count now
    week           the first week that a move made now counts for in full, or None
    """
    if stored.league_status(league_id) != "active":
        return None
    first_day = rosters.effective_day(league_id, now)
    league_rules = rules.for_day(league_id, first_day)
    return {
        "locked_until": locked_until(league_id, now),
        "locks_at": stored.next_lock(league_id, now),
        "claims_at": next_claims(league_id, now),
        "counts_from": first_day,
        "mode": league_rules["waivers"]["mode"],
        "rules": league_rules,
        "week": stored.next_open_week(league_id, now, first_day),
    }


def settled_at(league_id, clears_at, now):
    """When a claim is really settled. What falls due during a lock waits until rosters open again."""
    if clears_at <= now and due_until(league_id, now) is None:
        return stored.lock_at(league_id, now)["unlocks_at"]          # the site was down when it was due
    locked = stored.lock_at(league_id, clears_at)
    return locked["unlocks_at"] if locked and clears_at > locked["locks_at"] else clears_at


def ways_to_add(league_id, team_id, add, league_rules):
    """Who could go to make room for him: (items that fit, True if he also fits without dropping anybody)."""
    if stored.role_in_pool(league_id, add) is None or stored.owner(league_id, add):
        return [], False
    could_go = []
    for row in stored.roster(league_id, team_id):
        item = stored.item_in(row)
        if not stored.in_agreed_trade(league_id, item) and fits(league_id, team_id, [item], [add], league_rules):
            could_go.append(item)
    return could_go, fits(league_id, team_id, [], [add], league_rules)
