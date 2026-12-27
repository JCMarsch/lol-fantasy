"""Trades between two managers.

    offer()  ->  answer(yes)  ->  the others may object  ->  complete_due()
             ->  answer(no), withdraw(), or a counter offer: offer(..., answers=<the first trade>)

An offer is private to the two teams. Once it is agreed everybody can see it, and it goes through when the time
to object is over, or when rosters open again if that is later. Until then the league's rule says who can stop it:

    managers       vote(): enough objections cancel it. The two teams in the trade have no vote
    commissioner   stop()
    none           nobody. It goes through at once if rosters are open
    no_trades      there are no trades

force() is for the commissioner: it skips the time to object and nothing else.

Who holds whom is checked when a trade is offered, when it is agreed, and again when it goes through. All of it
happens under the database's write lock, so a trade and a drop at the same moment cannot both win.
"""

import logging

from database import connection as db
from database import moves as moves_stored
from database import screens
from database import trades as stored
from services import moves, projections, rosters
from services.rosters import MoveError

log = logging.getLogger(__name__)

LONGEST_NOTE = 200

# What a page says for the short code in a MoveError.
WORDS = {
    **moves.WORDS,
    "no_trades": "There are no trades in this league.",
    "both_sides": "Choose at least one player from each team.",
    "own_team": "Choose another manager to trade with.",
    "does_not_fit": "That doesn't fit both teams. Each needs a place for everybody it gets.",
    "deadline": "The trade deadline has passed, or the trade would go through after it.",
    "answered": "This offer isn't open any more.",
    "not_yours": "That isn't up to you.",
    "no_objections": "Nobody can object to this trade.",
}


def sentence(error):
    """The words for a MoveError."""
    return WORDS.get(str(error), WORDS["our_fault"])


# ── Making and answering offers ──────────────────────────────────────────────

def offer(league_id, from_team, to_team, gives, gets, note, now, answers=None):
    """Offer a trade. gives and gets are lists of items, seen from the team that offers. Returns its id.

    answers = the id of an offer you got and answer with this one. It is declined in the same step.
    Sending the same offer twice gives back the first one.
    """
    note = " ".join(note.split())[:LONGEST_NOTE]
    moves.catch_up(league_id, now)
    with db.transaction():
        same = _same_offer(league_id, from_team, to_team, gives, gets)
        if same:
            return same
        problem = whats_wrong(league_id, from_team, to_team, gives, gets, now)
        if problem:
            raise MoveError(problem)
        if answers:
            _open_offer(league_id, answers, asked_team=from_team, other_team=to_team)
            stored.resolve(league_id, answers, "declined", "Answered with another offer.", now)
        trade_id = stored.add_trade(league_id, from_team, to_team, note, gives, gets, now)
        who = moves_stored.managers(league_id).get(from_team) or "Another manager"
        _tell(league_id, trade_id, [to_team], f"{who} {'made you a counter offer' if answers else 'offers you a trade'}.")
    return trade_id


def whats_wrong(league_id, from_team, to_team, gives, gets, now):
    """Why this trade cannot be made as things stand, as a short code. None if it can."""
    if moves_stored.league_status(league_id) != "active":
        return "not_open"
    league_rules = moves.rules_now(league_id, now)
    if league_rules["trades"]["veto"] == "no_trades":
        return "no_trades"
    if from_team == to_team:
        return "own_team"
    if not gives or not gets:
        return "both_sides"
    if len(set(gives + gets)) != len(gives + gets):
        return "same_player"
    for team_id, given in ((from_team, gives), (to_team, gets)):
        for item in given:
            if moves_stored.owner(league_id, item) != team_id:
                return "not_on_roster"
            if moves_stored.in_agreed_trade(league_id, item):
                return "in_trade"
    last = deadline(league_id, league_rules)
    if last and would_complete_at(league_id, league_rules, now) > last:
        return "deadline"
    if not (moves.fits(league_id, from_team, gives, gets, league_rules)
            and moves.fits(league_id, to_team, gets, gives, league_rules)):
        return "does_not_fit"
    return None


def _same_offer(league_id, from_team, to_team, gives, gets):
    """The id of an open offer of exactly this, or None."""
    for trade in stored.offers_of(league_id, from_team):
        if (trade["from_team_id"], trade["to_team_id"]) == (from_team, to_team):
            old_gives, old_gets = sides(league_id, trade)
            if set(old_gives) == set(gives) and set(old_gets) == set(gets):
                return trade["id"]
    return None


def sides(league_id, trade):
    """(what the team that offered gives, what it gets), as two lists of items."""
    rows = stored.items(league_id, trade["id"])
    gives = [moves_stored.item_in(row) for row in rows if row["giver_id"] == trade["from_team_id"]]
    gets = [moves_stored.item_in(row) for row in rows if row["giver_id"] == trade["to_team_id"]]
    return gives, gets


def _open_offer(league_id, trade_id, asked_team, other_team=None):
    """The offer, if it was made to this team and is still open."""
    trade = stored.trade(league_id, trade_id)
    if trade is None or trade["to_team_id"] != asked_team or other_team not in (None, trade["from_team_id"]):
        raise MoveError("not_yours")
    if trade["status"] != "offered":
        raise MoveError("answered")
    return trade


def answer(league_id, trade_id, team_id, yes, now):
    """The team that was asked says yes or no. Returns how the trade stands: 'accepted', 'completed' or 'declined'."""
    moves.catch_up(league_id, now)
    with db.transaction():
        trade = stored.trade(league_id, trade_id)
        if trade and trade["to_team_id"] == team_id and trade["status"] in (("accepted", "completed") if yes else ("declined",)):
            return trade["status"]                       # tapped twice
        trade = _open_offer(league_id, trade_id, team_id)
        if yes:
            _accept(league_id, trade, now)
        else:
            stored.resolve(league_id, trade_id, "declined", None, now)
        status = stored.trade(league_id, trade_id)["status"]
        who = moves_stored.managers(league_id).get(team_id) or "The other manager"
        _tell(league_id, trade_id, [trade["from_team_id"]], f"{who} {'accepted' if yes else 'declined'} your trade.")
        if status == "accepted" and who_can_object(league_id, moves.rules_now(league_id, now)) == "managers":
            others = [other for other in moves_stored.waiver_order(league_id) if other not in (team_id, trade["from_team_id"])]
            _tell(league_id, trade_id, others, "A trade has been agreed. You can object until it goes through.")
    return status


def _accept(league_id, trade, now):
    gives, gets = sides(league_id, trade)
    problem = whats_wrong(league_id, trade["from_team_id"], trade["to_team_id"], gives, gets, now)
    if problem:
        raise MoveError(problem)
    completes_at = would_complete_at(league_id, moves.rules_now(league_id, now), now)
    stored.agree(league_id, trade["id"], completes_at)
    if completes_at <= now:
        _carry_out(league_id, trade, now)


def withdraw(league_id, trade_id, team_id, now):
    """The team that made the offer takes it back. Only possible until it is answered."""
    with db.transaction():
        trade = stored.trade(league_id, trade_id)
        if trade is None or trade["from_team_id"] != team_id:
            raise MoveError("not_yours")
        if trade["status"] == "withdrawn":
            return
        if trade["status"] != "offered":
            raise MoveError("answered")
        stored.resolve(league_id, trade_id, "withdrawn", None, now)


# ── When a trade goes through ────────────────────────────────────────────────

def would_complete_at(league_id, league_rules, agreed_at):
    """When a trade agreed at this moment goes through: after the time to object, and never during a lock."""
    hours = league_rules["trades"]["veto_hours"] if who_can_object(league_id, league_rules) else 0
    return _first_open_moment(league_id, moves.hours_later(agreed_at, hours))


def _first_open_moment(league_id, moment):
    locked = moves_stored.lock_at(league_id, moment)
    return locked["unlocks_at"] if locked else moment


def deadline(league_id, league_rules):
    """The last moment at which a trade can go through: when rosters open after the last week for trades.
    None if there is no deadline."""
    week_no = league_rules["trades"]["deadline_week"]
    week = stored.week(league_id, week_no) if week_no else None
    if not week:
        return None
    return week["unlocks_at"] or f"{week['ends_on']}T23:59:59Z"


# ── Stopping one ─────────────────────────────────────────────────────────────

def who_can_object(league_id, league_rules):
    """'managers', 'commissioner' or None. In a league of two there are no other managers, and with 0 hours
    there is no time to object."""
    veto = league_rules["trades"]["veto"]
    if not league_rules["trades"]["veto_hours"]:
        return None
    if veto == "managers":
        return veto if votes_needed(league_id, league_rules) else None
    return veto if veto == "commissioner" else None


def votes_needed(league_id, league_rules):
    """How many objections cancel a trade: the number in the rules, or more than half of the other teams.
    None if there is nobody who could object, in a league of two."""
    voters = stored.number_of_teams(league_id) - 2
    if voters < 1:
        return None
    return min(league_rules["trades"]["veto_votes"] or voters // 2 + 1, voters)


def vote(league_id, trade_id, team_id, objects, now):
    """A manager who is not in the trade objects, or takes the objection back. Returns how the trade stands."""
    with db.transaction():
        trade = stored.trade(league_id, trade_id)
        if objects and trade and trade["status"] == "vetoed" and team_id in stored.objectors(league_id, trade_id):
            return "vetoed"                              # tapped twice
        league_rules = _still_stoppable(league_id, trade, now)
        if who_can_object(league_id, league_rules) != "managers":
            raise MoveError("no_objections")
        if team_id in (trade["from_team_id"], trade["to_team_id"]):
            raise MoveError("not_yours")
        stored.save_vote(league_id, trade_id, team_id, objects)
        cancelled = len(stored.objectors(league_id, trade_id)) >= votes_needed(league_id, league_rules)
        if cancelled:
            stored.resolve(league_id, trade_id, "vetoed", "Enough managers objected.", now)
            _tell(league_id, trade_id, _both(trade), "Your trade was cancelled: enough managers objected.")
    return "vetoed" if cancelled else "accepted"


def stop(league_id, trade_id, user_id, why, now):
    """The commissioner cancels an agreed trade, in a league where that is the rule. Logged with the reason."""
    why = _reason(why)
    with db.transaction():
        trade = stored.trade(league_id, trade_id)
        if trade and trade["status"] == "vetoed" and trade["reason"] == why:
            return                                       # tapped twice
        if who_can_object(league_id, _still_stoppable(league_id, trade, now)) != "commissioner":
            raise MoveError("no_objections")
        stored.resolve(league_id, trade_id, "vetoed", why, now)
        stored.log(league_id, now, user_id, "trade_stopped", f"Trade stopped: {in_words(league_id, trade)}. {why}")
        _tell(league_id, trade_id, _both(trade), f"Your trade was stopped by the league's admin: {why}")


def _still_stoppable(league_id, trade, now):
    """The rules, if this trade is agreed but has not gone through yet."""
    if moves_stored.league_status(league_id) != "active":
        raise MoveError("not_open")
    if trade is None or trade["status"] != "accepted" or trade["completes_at"] <= now:
        raise MoveError("too_late")
    if trade["reason"]:                                  # see mark_forced() in database/trades.py
        raise MoveError("no_objections")
    return moves.rules_now(league_id, now)


def force(league_id, trade_id, user_id, why, now):
    """The commissioner puts a trade through. Logged with the reason.

    It has to be agreed by both managers. The time to object is skipped, but not the lock and not the check of who
    holds whom: if it cannot be done, MoveError says why and nothing has changed. Returns 'completed', or
    'accepted' if it waits for rosters to open.
    """
    why = _reason(why)
    moves.catch_up(league_id, now)
    complete_due(league_id, now)                         # it may be due already, and then the lock no longer matters
    with db.transaction():
        if moves_stored.league_status(league_id) != "active":
            raise MoveError("not_open")
        trade = stored.trade(league_id, trade_id)
        if trade and (trade["status"] == "completed" or (trade["status"] == "accepted" and trade["reason"])):
            return trade["status"]                       # tapped twice
        if trade is None or trade["status"] != "accepted":
            raise MoveError("answered")
        stored.mark_forced(league_id, trade_id, why)
        stored.log(league_id, now, user_id, "trade_forced", f"Trade put through: {in_words(league_id, trade)}. {why}")
        completes_at = _first_open_moment(league_id, now)
        stored.move_completion(league_id, trade_id, completes_at)
        if completes_at <= now:
            _carry_out(league_id, trade, now)
        status = stored.trade(league_id, trade_id)["status"]
        _tell(league_id, trade_id, _both(trade), f"The league's admin has put your trade through: {why}")
    return status


def _reason(why):
    why = " ".join((why or "").split())[:LONGEST_NOTE]
    if not why:
        raise MoveError("say_why")
    return why


# ── What the job does ────────────────────────────────────────────────────────

def complete_due(league_id, now):
    """For the job: complete accepted trades whose time to object is over. Nothing happens the second time.

    A trade that cannot be done any more is closed with the reason. It does not stop the next one.
    One that was due before the lock still goes through after it, as long as no match of the week has begun:
    the page has promised it for this week, and the job may just be a few minutes late.
    """
    news = []
    with db.transaction():
        if moves_stored.league_status(league_id) != "active":
            return
        until = moves.due_until(league_id, now)
        for trade in stored.due(league_id, now):
            if until is None or trade["completes_at"] > until:       # the lock has moved, or the job is very late
                stored.move_completion(league_id, trade["id"], _first_open_moment(league_id, now))
                continue
            news.append((trade, _try(league_id, trade, now)))
        _close_dead_offers(league_id, now)
        for trade, text in news:                         # saved together with the trades, see _tell() in services/moves.py
            _tell(league_id, trade["id"], _both(trade), text)


def _try(league_id, trade, now):
    """Complete one trade, or write down why not. Returns the sentence for the two managers."""
    try:
        with db.transaction():                           # if this fails, only this trade is undone
            _carry_out(league_id, trade, now)
        return "Your trade has gone through."
    except MoveError as error:
        reason = {"not_on_roster": "One of the players had already moved on.",
                  "no_slot": "One of the teams had no place left for that role."}.get(str(error), sentence(error))
    except Exception:
        log.exception("Trade %s of league %s failed", trade["id"], league_id)
        reason = WORDS["our_fault"]
    stored.resolve(league_id, trade["id"], "failed", reason, now)
    return f"Your trade didn't go through. {reason}"


def _carry_out(league_id, trade, now):
    """Swap the players. The one place where a trade is completed, whoever asked for it."""
    first, second = _both(trade)
    gives, gets = sides(league_id, trade)
    slots = moves.rules_now(league_id, now)["season"]["roster"]
    rosters.change(league_id, slots, {first: (gives, gets), second: (gets, gives)},
                   rosters.effective_day(league_id, now), "trade")
    stored.resolve(league_id, trade["id"], "completed", None, now)


def _close_dead_offers(league_id, now):
    """An offer nobody can accept any more, because a player has left or the deadline has passed, is closed."""
    for trade in stored.with_status(league_id, "offered"):
        gives, gets = sides(league_id, trade)
        problem = whats_wrong(league_id, *_both(trade), gives, gets, now)
        if problem in ("not_on_roster", "deadline", "no_trades"):
            stored.resolve(league_id, trade["id"], "failed", WORDS[problem], now)


# ── Words and pages ──────────────────────────────────────────────────────────

def _both(trade):
    return trade["from_team_id"], trade["to_team_id"]


def in_words(league_id, trade):
    """"Callum gives Viper, Meera gives Smash\""""
    people = moves_stored.managers(league_id)
    rows = stored.items(league_id, trade["id"])
    parts = []
    for team_id in _both(trade):
        given = " and ".join(row["name"] for row in rows if row["giver_id"] == team_id)
        parts.append(f"{people.get(team_id) or 'A team without a manager'} gives {given}")
    return ", ".join(parts)


def may_see(trade, team_id):
    """An offer belongs to the two teams until both have agreed. After that everybody can see it."""
    return trade["status"] in ("accepted", "completed", "vetoed") or trade["completes_at"] is not None \
        or team_id in _both(trade)


def compare(league_id, first, second, gives, gets, moment):
    """What a trade does to both teams from this moment on. first gives `gives` and gets `gets`.

    weeks      up to three weeks, without those in which no matches are known yet: [{"label", "kind", "first": (before, after), "second": (before, after)}, ...]
    each       {item: expected points in the first of those weeks}
    Everybody on a roster scores, so a team's week is the sum of its players. Without a weekly lock the first of
    these weeks may be half over: what was played before the trade stays where it is.
    """
    counts_from = rosters.effective_day(league_id, moment)               # after the last match of a week: the day after
    week = moves_stored.next_open_week(league_id, moment, counts_from)
    if week is None:
        return {"weeks": [], "each": {}}
    teams = {team: {moves_stored.item_in(row) for row in moves_stored.roster(league_id, team)} for team in (first, second)}
    everybody = list(teams[first] | teams[second])
    weeks, each = [], {}
    for one in moves_stored.weeks_from(league_id, week["week_no"], 3):
        if not screens.matches(league_id, one["starts_on"], one["ends_on"]):
            continue
        points = projections.still_to_come(league_id, everybody, one["starts_on"], one["ends_on"])
        before = {team: sum(points[item] for item in items) for team, items in teams.items()}
        moved = points
        if counts_from > one["starts_on"]:
            moved = projections.still_to_come(league_id, everybody, one["starts_on"], one["ends_on"],
                                               matches_from=counts_from)
        each = each or moved
        change = sum(moved.get(item, 0) for item in gets) - sum(moved.get(item, 0) for item in gives)
        weeks.append({"label": one["label"], "kind": one["kind"], "change": change,
                      "first": (before[first], before[first] + change),
                      "second": (before[second], before[second] - change)})
    return {"weeks": weeks, "each": each}


def _tell(league_id, trade_id, team_ids, text):
    moves.tell(league_id, team_ids, "trade", text, f"/l/{league_id}/trades/{trade_id}")
