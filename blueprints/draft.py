"""The draft room and everything it asks the server. Addresses start with /l/<league>/draft.

The room asks for `state` about once a second. All other addresses take JSON and answer with JSON:

    {"ok": true, "state": {...}}                                                done
    {"ok": false, "error": "taken", "message": "...", "state": {...}}           refused, nothing was changed

`error` is a short code for the script and `message` is the sentence for people.
An item is ["player", 7] or ["team", 3]. Without ?draft=<id> it is the league's real draft;
a practice draft is always named.
"""

from functools import wraps

from flask import abort, g, jsonify, redirect, render_template, request, url_for

from blueprints import _draft_page as draft_page
from blueprints._league import commissioner_required, league_blueprint, manager_required
from database import connection as db
from database import screens
from services import draft, draft_mock, draft_text, leagues, rules
from services.draft_board import DraftError, get_draft

LONGEST_LIST = 500


# ── What the browser sent ────────────────────────────────────────────────────
# Nothing in here is trusted: anything odd is refused before the engine sees it.

def _body():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise DraftError("bad_request")
    return body


def _number(value):
    # True and False count as whole numbers in Python, and the database holds numbers up to a limit.
    if type(value) is not int or not 0 <= value < 2**31:
        raise DraftError("bad_request")
    return value


def _yes_or_no(value):
    if not isinstance(value, bool):
        raise DraftError("bad_request")
    return value


def _item(value):
    if not isinstance(value, list) or len(value) != 2 or value[0] not in ("player", "team"):
        raise DraftError("bad_request")
    return (value[0], _number(value[1]))


def _list_of(check, value):
    if not isinstance(value, list) or len(value) > LONGEST_LIST:
        raise DraftError("bad_request")
    return [check(entry) for entry in value]


def _token(value):
    if not isinstance(value, str) or not 8 <= len(value) <= 64 or not value.isascii():
        raise DraftError("bad_request")
    return value


def _tap(body):
    """Which tap this is, so that the engine can tell an old one that arrives late from a new one."""
    return draft.Tap(_token(body.get("page")), _number(body.get("tap")), _number(body.get("knows")))


# ── Which draft, and who asks ────────────────────────────────────────────────

def _league_id():
    return g.league["id"]


def _team_id():
    """The reader's own team, or None for a commissioner who does not play."""
    return g.team["id"] if g.team else None


def _draft_in_the_address():
    """The number in ?draft=, or None if it is not there.

    Anything else, such as ?draft=undefined from a mistake in a script, must not mean "the real draft",
    or a tap in a practice draft would count in the real one.
    """
    text = request.args.get("draft")
    if text is None:
        return None
    if not (text.isascii() and text.isdigit() and len(text) < 19):       # longer than the database can hold
        raise DraftError("no_such_draft")
    return int(text)


def _find_draft():
    """The id of the draft this request is about. A practice draft of somebody else does not exist for you."""
    wanted = _draft_in_the_address()
    with db.reading():                                   # one connection for all of it, because this runs very often
        if wanted is not None:
            found = get_draft(_league_id(), wanted)
            if not draft_mock.may_see(_league_id(), found, _team_id(), g.user["id"]):
                raise DraftError("no_such_draft")
            return found["id"]
        real = draft.real_draft(_league_id())
        if real and (real["status"] != "lobby" or not draft.teams_without_seat(_league_id(), real["id"])):
            return real["id"]
        if not screens.has_rules(_league_id()):          # a league that somebody has only just made
            raise DraftError("no_rules")
    return draft.open_lobby(_league_id(), g.user["id"])  # the first visit, or somebody has joined


def _state(draft_id, seen=None, seen_mine=None):
    """The engine's answer. If anything changed, also everything else that the page shows about it."""
    with db.reading():
        answer = draft.state(_league_id(), draft_id, _team_id(), seen, seen_mine)
        if "status" in answer:                           # the long answer
            draft_page.complete(draft_id, answer)
            answer["feed"] = draft_text.feed(_league_id(), draft_id, _names(answer))
            answer["practice"] = draft_mock.playing_in(_league_id(), _team_id())
        return answer


def _names(answer):
    """What the room calls each team: by its manager, not by the name of the team."""
    return {team["team_id"]: team["who"] for team in answer["teams"]}


def _json_answer(view):
    """Wraps every address that answers with JSON: find the draft, run the view, turn errors into answers."""
    @wraps(view)
    def inner():
        draft_id = None
        try:
            draft_id = _find_draft()
            answer, code = view(draft_id), 200
        except DraftError as error:
            answer, code = _refused(str(error), draft_id)
        except rules.RuleError as error:                 # for example more playoff places than teams
            answer = {"ok": False, "error": "rules", "message": ". ".join(error.problems.values())}
            code = 409
        except leagues.LeagueError as error:             # for example no weeks to play yet
            answer, code = {"ok": False, "error": "setup", "message": str(error)}, 409
            if "weeks" in error.problems:                # then the page offers a way on
                answer["test_weeks"] = leagues.can_have_test_weeks(_league_id())
        response = jsonify(answer)
        response.headers["Cache-Control"] = "no-store"   # private to one person and old after a second
        return response, code
    return inner


def _refused(error, draft_id):
    if draft_id is None or error == "no_such_draft":     # not found, or a practice draft that was ended just now
        return {"ok": False, "error": error, "message": draft_text.REFUSED.get(error, error)}, 404
    body = request.get_json(silent=True)
    item = body.get("item") if isinstance(body, dict) else None
    state_now = _state(draft_id)
    message = draft_text.refusal(error, _league_id(), draft_id, item if error == "taken" else None, draft.now_ms(),
                                 _names(state_now))
    return ({"ok": False, "error": error, "message": message, "state": state_now},
            400 if error == "bad_request" else 409)


def _done(draft_id, **more):
    return {"ok": True, **more, "state": _state(draft_id)}


# ── Pages ────────────────────────────────────────────────────────────────────

def room():
    """The page. It shows the state from the start, so it is right even before the first poll."""
    try:
        draft_id = _find_draft()
    except DraftError as error:
        if "draft" in request.args:
            abort(404)
        # A season that never had a draft here, or a league without rules yet: a page that says so, not an error.
        return render_template("draft/none.html", message=draft_text.REFUSED[str(error)])
    now = _state(draft_id)
    data = draft_page.data(draft_id, now)
    painted = next((person["look"] for person in data["people"] if person["key"] == data["painted"]), None)
    return render_template("draft/room.html", state=now, data=data, painted=painted)


def mock_page():
    """Your practice draft if you have one, otherwise the normal room, where you can start one."""
    mock = draft_mock.mine(_league_id(), g.user["id"])
    return redirect(url_for("draft.room", league_id=_league_id(), draft=mock["id"] if mock else None))


# ── Reading ──────────────────────────────────────────────────────────────────

def state(draft_id):
    """?v= and ?mine= are the numbers the page already has. Asking counts as being in the room."""
    if _team_id():
        draft.seen(_league_id(), draft_id, _team_id())
    return _state(draft_id, request.args.get("v", type=int), request.args.get("mine", type=int))


def players(draft_id):
    """The same as in the page. The page asks again when the draft starts: from then on the points are fixed."""
    return {"players": draft_page.people(draft_id)}


# ── Taking part. Always for the signed-in manager's own team, whoever that is ──

def choose(draft_id):
    body = _body()
    item = None if body.get("item") is None else _item(body["item"])
    draft.choose(_league_id(), draft_id, _number(body.get("turn")), _team_id(), item, tap=_tap(body))
    return _done(draft_id, saved=item)


def pick(draft_id):
    body = _body()
    result = draft.pick(_league_id(), draft_id, _number(body.get("turn")), _team_id(), _item(body.get("item")),
                        _token(body.get("token")), g.user["id"], tap=_tap(body))
    return _done(draft_id, result=result)


def queue(draft_id):
    """`before` and `list_no` are the list the page was showing, so an old page cannot overwrite a newer list."""
    body = _body()
    problems = draft.set_queue(_league_id(), draft_id, _team_id(),
                               _list_of(_item, body.get("items")), _list_of(_item, body.get("before")),
                               list_no=_number(body.get("list_no")))
    return _done(draft_id, not_saved=[{"item": item, "reason": reason} for item, reason in problems])


def here(draft_id):
    draft.i_am_here(_league_id(), draft_id, _team_id())
    return _done(draft_id)


def ready(draft_id):
    draft.ready(_league_id(), draft_id, _team_id(), _yes_or_no(_body().get("on")))
    return _done(draft_id)


def autopick(draft_id):
    """"I can't make it, use my list." """
    draft.autopick(_league_id(), draft_id, _team_id(), _yes_or_no(_body().get("on")), g.user["id"])
    return _done(draft_id)


def start_mock(_real_draft_id):
    """Alone against bots. It starts at once."""
    league_id = _league_id()
    mock_id = draft_mock.start_alone(league_id, _team_id(), g.user["id"], draft.projected_points(league_id))
    return _done(mock_id, draft=mock_id)


def end_mock(_draft_id):
    draft_mock.end(_league_id(), g.user["id"])
    return {"ok": True}


# ── The commissioner's panel. Every action is written in the feed ────────────

def start(draft_id):
    """The real draft first makes sure that the season is ready: weeks that have begun meanwhile are left out,
    and a league that still misses something is told what.

    {"test_weeks": true} = no fixtures are published yet, so make up some weeks first. If the start is refused for
    another reason, they are gone again."""
    league_id, wants_test_weeks = _league_id(), _body().get("test_weeks") is True
    with db.transaction():
        found = get_draft(league_id, draft_id)
        if found["kind"] == "real" and found["status"] == "lobby":
            if wants_test_weeks and leagues.can_have_test_weeks(league_id):              # not on a second tap
                leagues.add_test_weeks(league_id, g.user["id"], draft.as_text(draft.now_ms()))
            leagues.start_season(league_id, g.user["id"])
        draft.kick_off(league_id, draft_id, draft.projected_points(league_id), g.user["id"])
    return _done(draft_id)


def pause(draft_id):
    draft.pause(_league_id(), draft_id, g.user["id"])
    return _done(draft_id)


def resume(draft_id):
    draft.resume(_league_id(), draft_id, g.user["id"])
    return _done(draft_id)


def undo(draft_id):
    """{"turn": first pick to take back, "current_turn": the turn the page showed as current, "version": its version}"""
    body = _body()
    draft.undo_to(_league_id(), draft_id, _number(body.get("turn")), g.user["id"],
                  expected_turn=_number(body.get("current_turn")), version=_number(body.get("version")))
    return _done(draft_id)


def assign(draft_id):
    body = _body()
    result = draft.assign(_league_id(), draft_id, _number(body.get("turn")), _number(body.get("team")),
                          _item(body.get("item")), g.user["id"], _token(body.get("token")),
                          version=_number(body.get("version")))
    return _done(draft_id, result=result)


def order(draft_id):
    """{"teams": [3, 1, 2]}, or {"how": "random"} or {"how": "reverse_last_season"}, and the "version" the page showed"""
    body = _body()
    version = _number(body.get("version"))
    if "how" in body:
        draft.draw_order(_league_id(), draft_id, body["how"], g.user["id"], version=version)
    else:
        draft.set_order(_league_id(), draft_id, _list_of(_number, body.get("teams")), g.user["id"], version=version)
    return _done(draft_id)


def clock(draft_id):
    """{"add_seconds": 60} for this pick, or {"pick_seconds": 90} from the next pick on (0 = no clock)"""
    body = _body()
    if "add_seconds" in body:
        draft.add_time(_league_id(), draft_id, _number(body["add_seconds"]), g.user["id"])
    else:
        draft.set_pick_seconds(_league_id(), draft_id, _number(body.get("pick_seconds")), g.user["id"])
    return _done(draft_id)


def rehearse(_real_draft_id):
    """A practice draft for the whole group, with its own lobby. Every other address here works for it
    too, with ?draft=<id>, so the commissioner can practise their part."""
    mock_id = draft_mock.open_for_everyone(_league_id(), g.user["id"])
    return _done(mock_id, draft=mock_id)


def end_rehearsal(_draft_id):
    """The same as end_mock(), for a commissioner without a team of their own."""
    draft_mock.end(_league_id(), g.user["id"])
    return {"ok": True}


def autopick_for(draft_id):
    """{"team": 3, "on": true} for a friend who sends a message that they cannot come."""
    body = _body()
    draft.autopick(_league_id(), draft_id, _number(body.get("team")), _yes_or_no(body.get("on")), g.user["id"])
    return _done(draft_id)


# ── Addresses, and who may use them ──────────────────────────────────────────

PAGES = {"/draft": room, "/draft/mock": mock_page}

READ = {"/draft/state": state, "/draft/players": players}

MANAGER = {                                              # needs a team in this league
    "/draft/choose": choose,
    "/draft/pick": pick,
    "/draft/queue": queue,
    "/draft/here": here,
    "/draft/ready": ready,
    "/draft/autopick": autopick,
    "/draft/mock": start_mock,
    "/draft/mock/end": end_mock,
}

COMMISSIONER = {
    "/draft/admin/start": start,
    "/draft/admin/pause": pause,
    "/draft/admin/resume": resume,
    "/draft/admin/undo": undo,
    "/draft/admin/assign": assign,
    "/draft/admin/order": order,
    "/draft/admin/clock": clock,
    "/draft/admin/autopick": autopick_for,
    "/draft/admin/mock": rehearse,
    "/draft/admin/mock/end": end_rehearsal,
}


def make_blueprint():
    """All draft pages behind the league door.

    league_blueprint() lets only members of the league in. The two other functions check for a team
    and for the commissioner.
    """
    pages = league_blueprint("draft", __name__)
    for address, view in PAGES.items():
        pages.add_url_rule(address, view.__name__, view)
    for address, view in READ.items():
        pages.add_url_rule(address, view.__name__, _json_answer(view))
    for address, view in MANAGER.items():
        pages.add_url_rule(address, view.__name__, manager_required(_json_answer(view)), methods=["POST"])
    for address, view in COMMISSIONER.items():
        pages.add_url_rule(address, view.__name__, commissioner_required(_json_answer(view)), methods=["POST"])
    return pages


bp = make_blueprint()                                    # what app.py looks for
