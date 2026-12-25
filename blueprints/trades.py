"""Trades: build an offer, look at one, answer it, object to it, and what the commissioner can do.

    GET  /trades/new             ?with=<team>&give=player-3&get=player-8, or ?answers=<trade> for a counter offer
    POST /trades/check           for static/js/trades.js: what the players ticked so far would do
    POST /trades                 send the offer
    GET  /trades/<id>            one trade
    POST /trades/<id>/answer     yes=1 accepts, anything else declines
    POST /trades/<id>/withdraw   take your own offer back
    POST /trades/<id>/vote       objects=1 objects, anything else takes the objection back
    POST /trades/<id>/force      the commissioner puts it through at once
    POST /trades/<id>/stop       the commissioner stops it, where that is the rule
"""

from flask import abort, flash, g, jsonify, redirect, render_template, request, url_for

import clock
import helpers
from blueprints._league import commissioner_required, league_blueprint, manager_required
from database import connection as db
from database import moves as stored_moves
from database import trades as stored
from services import moves, player_facts, projections, trades
from services.rosters import MoveError

bp = league_blueprint("trades", __name__)

ROLE_ORDER = ["Top", "Jungle", "Mid", "ADC", "Support", "Team"]


def now():
    return helpers.utc_text(clock.now_utc())


def _read_items(texts):
    """What the browser sent as a list of items. Anything that is not one is left out."""
    items = [moves.read_item(text) for text in texts if isinstance(text, str)]
    return [item for item in items if item]


def _trade_number(text):
    """The number of a trade from a form or an address. None if it is not one, or too big for the database."""
    return int(text) if text and text.isascii() and text.isdigit() and len(text) <= 18 else None


def _other_team(number):
    """The fantasy team with this number, or None if there is none or it is your own."""
    return next((team for team in g.teams if str(team["id"]) == str(number) and team["id"] != g.team["id"]), None)


def _people(league_id, team_id):
    """The roster in the usual order of roles: [{"item", "name", "role"}]"""
    rows = [{"item": stored_moves.item_in(row), "name": row["name"], "role": row["role"]}
            for row in stored_moves.roster(league_id, team_id)]
    return sorted(rows, key=lambda one: ROLE_ORDER.index(one["role"]))


# ── Building an offer ────────────────────────────────────────────────────────

@bp.get("/trades/new")
@manager_required
def new():
    answers = _trade_number(request.args.get("answers"))
    other = _other_team(request.args.get("with"))
    gives, gets = _read_items(request.args.getlist("give")), _read_items(request.args.getlist("get"))
    if answers:
        first = stored.trade(g.league["id"], answers)
        if first is None or first["to_team_id"] != g.team["id"] or first["status"] != "offered":
            abort(404)
        other = _other_team(first["from_team_id"])
        gets, gives = trades.sides(g.league["id"], first)      # what they give is what you get
    return _show_builder(other, gives, gets, "", answers)


def _show_builder(other, gives, gets, note, answers, problem=None):
    league_id, moment = g.league["id"], now()
    with db.reading():
        situation = moves.situation(league_id, moment)
        page = {"situation": situation, "managers": stored_moves.managers(league_id), "other": other, "gives": gives,
                "gets": gets, "note": note, "answers": answers, "problem": problem, "longest_note": trades.LONGEST_NOTE,
                "others": [team for team in g.teams if team["id"] != g.team["id"]]}
        if situation:
            page["terms"] = _terms(league_id, situation["rules"], moment)
            if other:
                effect = trades.compare(league_id, g.team["id"], other["id"], gives, gets, page["terms"]["completes_at"])
                page.update(effect=effect, mine=_people(league_id, g.team["id"]), theirs=_people(league_id, other["id"]),
                            verdict=_verdict(league_id, other, gives, gets, effect, moment))
    return render_template("trades/new.html", **page), 400 if problem else 200


def _terms(league_id, league_rules, moment):
    """The league's rules for trades as they stand now, for the texts on the page."""
    return {
        "allowed": league_rules["trades"]["veto"] != "no_trades",
        "who_can_object": trades.who_can_object(league_id, league_rules),
        "votes_needed": trades.votes_needed(league_id, league_rules),
        "voters": len(g.teams) - 2,
        "hours": league_rules["trades"]["veto_hours"],
        "completes_at": trades.would_complete_at(league_id, league_rules, moment),
        "deadline": trades.deadline(league_id, league_rules),
    }


def _verdict(league_id, other, gives, gets, effect, moment):
    """One line about the players ticked so far: {"ok": can it be sent, "title", "say"}"""
    if not gives and not gets:
        return {"ok": False, "title": "Nobody chosen yet", "say": "Pick at least one player from each side."}
    problem = trades.whats_wrong(league_id, g.team["id"], other["id"], gives, gets, moment)
    week = effect["weeks"][0] if effect["weeks"] else None
    if problem:
        return {"ok": False, "title": "Can't be sent yet", "say": trades.WORDS[problem]}
    title = f"{helpers.signed(week['change'])} for you in {week['label']}" if week else "Ready to send"
    return {"ok": True, "title": title, "say": "Projected points. It fits both teams." if week else "It fits both teams."}


@bp.post("/trades/check")
@manager_required
def check():
    """Changes nothing. The page asks again after every tick."""
    asked = request.get_json(silent=True)
    if not isinstance(asked, dict) or not isinstance(asked.get("give"), list) or not isinstance(asked.get("get"), list):
        return jsonify(error="Something was missing. Reload the page."), 400
    other, league_id, moment = _other_team(asked.get("with")), g.league["id"], now()
    if other is None:
        return jsonify(error="Choose who to trade with first."), 400
    gives, gets = _read_items(asked["give"]), _read_items(asked["get"])
    with db.reading():
        situation = moves.situation(league_id, moment)
        if situation is None:
            return jsonify(error=trades.WORDS["not_open"]), 400
        completes_at = trades.would_complete_at(league_id, situation["rules"], moment)
        effect = trades.compare(league_id, g.team["id"], other["id"], gives, gets, completes_at)
        return jsonify(_verdict(league_id, other, gives, gets, effect, moment))


@bp.post("/trades")
@manager_required
def create():
    other = _other_team(request.form.get("with"))
    gives, gets = _read_items(request.form.getlist("give")), _read_items(request.form.getlist("get"))
    answers, note = _trade_number(request.form.get("answers")), request.form.get("note", "")
    if other is None:
        flash(trades.WORDS["own_team"], "error")
        return redirect(url_for("trades.new"))
    try:
        trade_id = trades.offer(g.league["id"], g.team["id"], other["id"], gives, gets, note, now(), answers)
    except MoveError as error:
        return _show_builder(other, gives, gets, note[:trades.LONGEST_NOTE], answers, trades.sentence(error))
    flash("Offer sent. Until it is accepted, only the two of you can see it.")
    return redirect(url_for("trades.show", trade_id=trade_id))


# ── Looking at one ───────────────────────────────────────────────────────────

def _find(trade_id):
    """The trade, or "page not found" for somebody it is hidden from. That includes the commissioner."""
    trade = stored.trade(g.league["id"], trade_id)
    if trade is None or not trades.may_see(trade, g.team["id"] if g.team else None):
        abort(404)
    return trade


@bp.get("/trades/<int:trade_id>")
def show(trade_id):
    return _show(trade_id)


def _show(trade_id, problem=None):
    league_id, moment = g.league["id"], now()
    with db.reading():
        trade = _find(trade_id)
        # The team on the left: yours if you are in it, otherwise the one that made the offer.
        left, right = trade["from_team_id"], trade["to_team_id"]
        gives, gets = trades.sides(league_id, trade)
        if g.team and g.team["id"] == right:
            left, right, gives, gets = right, left, gets, gives
        situation = moves.situation(league_id, moment)
        is_open = trade["status"] in ("offered", "accepted")
        page = {"trade": trade, "left": left, "right": right, "is_mine": bool(g.team) and g.team["id"] == left,
                "managers": stored_moves.managers(league_id), "situation": situation, "problem": problem, "is_open": is_open,
                "team_names": {team["id"]: team["name"] for team in g.teams}, "effect": {"weeks": [], "each": {}},
                "objectors": stored.objectors(league_id, trade_id), "terms": None, "whats_wrong": None}
        if is_open and situation:
            page["terms"] = terms = _terms(league_id, situation["rules"], moment)
            page["effect"] = trades.compare(league_id, left, right, gives, gets, trade["completes_at"] or terms["completes_at"])
            if trade["status"] == "offered":
                code = trades.whats_wrong(league_id, trade["from_team_id"], trade["to_team_id"],
                                          *trades.sides(league_id, trade), moment)
                page["whats_wrong"] = trades.WORDS[code] if code else None
        items = stored.items(league_id, trade_id)
        each = page["effect"]["each"]
        page["pairs"] = _pairs(items, left, each)
        page["lead"] = _lead(page["pairs"])
        page["facts"] = projections.details(league_id, [*gives, *gets], player_facts.after_today(moment)) if each else {}
        page["totals"] = {left: _total(gives, each), right: _total(gets, each)}
        page["names"] = {team: " and ".join(row["name"] for row in items if row["giver_id"] == team) for team in (left, right)}
    return render_template("trades/show.html", **page), 400 if problem else 200


def _total(items, expected):
    """What these are expected to score together. None if nobody can say, for example after the season."""
    return sum(expected.get(item, 0) for item in items) if expected else None


def _lead(pairs):
    """The pair for the picture at the top: the one with the widest gap. None if one side gives nobody."""
    whole = [pair for pair in pairs if pair["left"] and pair["right"]]
    return max(whole, key=lambda pair: abs((pair["left"]["points"] or 0) - (pair["right"]["points"] or 0)), default=None)


def _pairs(items, left, expected):
    """Who goes against whom in the list: the same role side by side where there is one, the rest after that.
    [{"left": side or None, "right": side or None, "slot": "Mid"}]"""
    sides = {True: [], False: []}
    for row in items:
        item = stored_moves.item_in(row)
        role = stored_moves.known_role(g.league["id"], item)
        sides[row["giver_id"] == left].append({"item": item, "name": row["name"], "role": role, "points": expected.get(item)})
    pairs, others = [], list(sides[False])
    for one in sides[True]:
        match = next((other for other in others if other["role"] == one["role"]), None)
        if match:
            others.remove(match)
        pairs.append({"left": one, "right": match})
    for pair in pairs:                                   # whoever is left over fills the gaps
        if pair["right"] is None and others:
            pair["right"] = others.pop(0)
    pairs += [{"left": None, "right": other} for other in others]
    for pair in pairs:
        roles = {helpers.role_name(side["role"]) for side in (pair["left"], pair["right"]) if side and side["role"]}
        pair["slot"] = roles.pop() if len(roles) == 1 else "Swap"
    return pairs


# ── The buttons ──────────────────────────────────────────────────────────────

SAID = {
    "accepted": "Accepted. It goes through at the time on this page.",
    "completed": "The trade has gone through.",
    "declined": "Offer declined.",
    "vetoed": "That was enough. The trade is cancelled.",
}


def _do(trade_id, action):
    """Run action() and show the trade again, with what happened or why it did not."""
    _find(trade_id)
    try:
        said = action()
    except MoveError as error:
        return _show(trade_id, trades.sentence(error))
    flash(said)
    return redirect(url_for("trades.show", trade_id=trade_id))


@bp.post("/trades/<int:trade_id>/answer")
@manager_required
def answer(trade_id):
    yes = request.form.get("yes") == "1"
    return _do(trade_id, lambda: SAID[trades.answer(g.league["id"], trade_id, g.team["id"], yes, now())])


@bp.post("/trades/<int:trade_id>/withdraw")
@manager_required
def withdraw(trade_id):
    def action():
        trades.withdraw(g.league["id"], trade_id, g.team["id"], now())
        return "Your offer is withdrawn."
    return _do(trade_id, action)


@bp.post("/trades/<int:trade_id>/vote")
@manager_required
def vote(trade_id):
    objects = request.form.get("objects") == "1"

    def action():
        status = trades.vote(g.league["id"], trade_id, g.team["id"], objects, now())
        if status == "vetoed":
            return SAID["vetoed"]
        return "Your objection is in." if objects else "You don't object any more."
    return _do(trade_id, action)


@bp.post("/trades/<int:trade_id>/force")
@commissioner_required
def force(trade_id):
    return _do(trade_id, lambda: SAID[trades.force(g.league["id"], trade_id, g.user["id"], request.form.get("why"), now())])


@bp.post("/trades/<int:trade_id>/stop")
@commissioner_required
def stop(trade_id):
    def action():
        trades.stop(g.league["id"], trade_id, g.user["id"], request.form.get("why"), now())
        return "The trade is stopped."
    return _do(trade_id, action)
