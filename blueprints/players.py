"""Everybody who can be on a team, and a page about each of them.

    GET  /players                       the list: search, role, who is free, and what each would add to your team
                                        ?q=ruler  ?role=Mid  ?who=free or all  ?sort=best  ?for=player-7
    GET  /players/<player_id>           one player
    GET  /pro-teams/<pro_team_id>       one pro team
    POST /players/list                  your list for the draft: put somebody on it, take them off, move them up

Adding somebody during the season happens on the page /moves/new, which also asks who goes. The list for the draft
is the one that the draft room shows. It is changed only through services/draft.py.
"""

from flask import abort, flash, g, redirect, render_template, request, url_for

import helpers
from blueprints._league import league_blueprint, manager_required
from blueprints._reading import my_season, now, soon
from database import connection as db
from database import moves as stored_moves
from database import screens
from services import draft, draft_text, headlines, moves, player_facts, week_facts
from services.draft_board import DraftError, get_list, get_seat

bp = league_blueprint("players", __name__)

BEFORE_THE_SEASON = ("setup", "drafting")
NEXT_MATCHES = 4
WEEKS_SHOWN = 2              # on a player's page. The older ones are behind a button

# The ways to sort the list: what the page calls it, and the figure in a person.
SORTS = {"best": ("Best for you", "gain"), "projected": ("Projected", "projected"), "average": ("Points a game", "average"),
         "last3": ("Last 3 games", "last3")}


# ── The list ─────────────────────────────────────────────────────────────────

@bp.get("/players")
def index():
    league_id, team_id = g.league["id"], g.team["id"] if g.team else None
    leaves = moves.read_item(request.args.get("for"))
    with db.reading():                                   # everything on the page is from the same moment
        found = player_facts.board(league_id, now(), team_id, leaves)
        people = found["people"]
        if leaves and (leaves not in people or people[leaves]["owner"] != team_id or not found["situation"]):
            return redirect(url_for("players.index"))    # an old address: that player has left your team since
        before = g.league["status"] in BEFORE_THE_SEASON
        if before:
            _mark_drafted(people)
        better = player_facts.swaps(found) if team_id and found["situation"] else {}
        sorts = _sorts(found)
        chosen = _chosen(sorts)
        page = {
            **found, "leaves": people.get(leaves), "sorts": sorts, "chosen": chosen, "before": before,
            "rows": _rows(found, chosen, leaves), "managers": stored_moves.managers(league_id),
            "good": {person["item"] for options in better.values() for person in options},
            "best": player_facts.best_swap(better), "mine": _mine(found, team_id), "my_list": None,
            "drafting": _draft_status(league_id) if before else None, "starts": screens.draft_time(league_id),
        }
        if before and team_id:
            items, page["list_no"] = _my_list(league_id, team_id)
            page["my_list"] = [people[item] for item in items if item in people]
    return render_template("players/index.html", **page)


def _sorts(found):
    """The ways that make sense now. Without a team nothing can be best for you, and without a week nothing is projected."""
    if not found["week"]:
        return {key: SORTS[key] for key in ("average", "last3")}
    if not found["team_id"]:
        return {key: SORTS[key] for key in ("projected", "average", "last3")}
    return SORTS


def _chosen(sorts):
    """What the visitor asked for, with the usual answer wherever that is nothing we know."""
    role, who, sort = (request.args.get(name) for name in ("role", "who", "sort"))
    usual = "all" if g.league["status"] == "complete" else "free"
    return {"q": (request.args.get("q") or "").strip()[:40], "role": role if role in player_facts.ROLES else "",
            "who": who if who in ("free", "all") else usual, "sort": sort if sort in sorts else next(iter(sorts))}


def _rows(found, chosen, leaves):
    """Everybody, best first. Whoever does not match the search is hidden and not left out, because the script can
    then show them without asking the server again."""
    figure = SORTS[chosen["sort"]][1]
    rows = [person for person in found["people"].values() if person["owner"] or person["in_pool"]]
    if leaves:                                           # only those who can have this place
        rows = [person for person in rows if person["instead_of"] == leaves]
    rows.sort(key=lambda person: (person[figure] is None, -(person[figure] or 0), person["name"].lower()))
    for person in rows:
        person["shown"] = _matches(person, chosen)
        person["upcoming"] = [{"against": match["against"], "at": soon(match["starts_at"])[:3] or helpers.day(match["match_date"])[:3]}
                              for match in person["upcoming"]]
    return rows


def _matches(person, chosen):
    words = f"{person['name']} {person['short']} {person['pro_name']}".lower()
    return (chosen["q"].lower() in words and chosen["role"] in ("", person["role"])
            and (chosen["who"] == "all" or person["owner"] is None))


def _mine(found, team_id):
    """Your own line-up with what is expected of each, to compare the others with."""
    if not found["situation"]:
        return []
    slots = [slot["slot"] for slot in found["situation"]["rules"]["season"]["roster"]]
    mine = {person["slot"]: person for person in found["people"].values() if team_id and person["owner"] == team_id}
    return [(slot, mine.get(slot)) for slot in slots] if mine else []


# ── The list for the draft ───────────────────────────────────────────────────

def _draft_status(league_id):
    row = draft.real_draft(league_id)
    return row["status"] if row else "lobby"


def _mark_drafted(people):
    """During the draft nobody is on a roster yet. Whoever has been picked belongs to that team all the same."""
    for item, team_id in screens.drafted(g.league["id"]).items():
        if item in people:
            people[item]["owner"] = team_id


def _my_list(league_id, team_id):
    """The list, and how often it has changed. The page sends both back, see draft.set_queue()."""
    row = draft.real_draft(league_id)
    if row is None or team_id in draft.teams_without_seat(league_id, row["id"]):
        return [], 0
    return get_list(league_id, row["id"], team_id), get_seat(league_id, row["id"], team_id)["list_no"]


@bp.post("/players/list")
@manager_required
def change_list():
    """The page says what the list looked like (before), so that an old page can't undo what you did on your phone."""
    item = moves.read_item(request.form.get("item"))
    before = [one for one in (moves.read_item(code) for code in request.form.get("before", "").split(",")) if one]
    try:
        draft_id = draft.open_lobby(g.league["id"], g.user["id"])
        after = _changed(before, item, request.form.get("do"))
        problems = draft.set_queue(g.league["id"], draft_id, g.team["id"], after, before, in_the_room=False,
                                   list_no=helpers.whole_number(request.form.get("list_no")))
    except DraftError as error:
        flash(draft_text.refusal(str(error), g.league["id"], None), "error")
    else:
        if any(one == item for one, _ in problems):
            flash("That player can't be drafted in this league.", "error")
        else:
            flash("Your list is saved.")
    return redirect(helpers.player_url(item) if request.form.get("from") == "player" and item else url_for("players.index") + "#your-list")


def _changed(items, item, what):
    """The list after one press of a button."""
    others = [one for one in items if one != item]
    if what == "add" and item:
        return others + [item]
    if what == "earlier" and item in items:
        place = max(0, items.index(item) - 1)
        return others[:place] + [item] + others[place:]
    if what == "remove":
        return others
    return items


# ── One player or pro team ───────────────────────────────────────────────────

@bp.get("/players/<int:player_id>")
def show(player_id):
    return _show(("player", player_id))


@bp.get("/pro-teams/<int:pro_team_id>")
def pro_team(pro_team_id):
    return _show(("team", pro_team_id))


def _show(item):
    league_id, team_id = g.league["id"], g.team["id"] if g.team else None
    with db.reading():
        found = player_facts.board(league_id, now(), team_id)
        person = player_facts.person_of(league_id, item, found, now())
        if person is None:
            abort(404)
        before = g.league["status"] in BEFORE_THE_SEASON
        if before:
            _mark_drafted(found["people"])
        season = my_season()
        story = player_facts.story(league_id, item, now(), season["weeks"])
        my_list, list_no = _my_list(league_id, team_id) if before and team_id else (None, None)
        colleagues = _colleagues(league_id, item, found["people"]) if item[0] == "team" else []
        page = {
            **found, "person": person, "story": story, "before": before, "managers": stored_moves.managers(league_id),
            "drafting": _draft_status(league_id) if before else None, "my_list": my_list, "list_no": list_no,
            "figures": player_facts.season_figures(league_id, item, person["role"], story["games"], now()) if story["games"] else None,
            "verdict": _verdict(person), "colleagues": colleagues, "champion": _most_played(story["games"]),
            "weeks": _log(story["matches"]), "weeks_shown": WEEKS_SHOWN, "history": _history(league_id, item, season),
            "was_dropped": screens.was_dropped(league_id, item),
            "next_matches": _next_matches(season, person), "this_week": _this_week(season, story),
        }
    page["painted"] = helpers.card_look(item, lead=colleagues[0]["item"] if colleagues else None)
    return render_template("players/show.html", **page)


def _colleagues(league_id, item, people):
    """The players of a pro team, the one who scores most first. The painting is theirs."""
    items = [screens.item_of(row) for row in screens.line_up_of(league_id, item[1])]
    return sorted((people[one] for one in items if one in people), key=lambda person: -(person["average"] or 0))


def _verdict(person):
    """How they are doing, in one line, by the same rule as the words "In form" on a card."""
    if person["last3"] is None or person["average"] is None:
        return ""
    word = {"up": "In form", "down": "Out of form", "steady": "Steady"}[helpers.form_of(person)]
    gap = headlines.gap_of(person["last3"], person["average"])
    compared = f"{helpers.pts(abs(gap))} {'above' if gap > 0 else 'below'} their average" if gap else "level with their average"
    return f"{word}: {helpers.pts(person['last3'])} over their last\u00a03, {compared}"


def _most_played(games):
    """(champion, how many games) of this season, or None. Pro teams have no champion."""
    names = [game["champion"] for game in games if game.get("champion")]
    return max(((name, names.count(name)) for name in set(names)), key=lambda pair: (pair[1], pair[0]), default=None)


def _log(matches):
    """The matches by week, the newest week first: [{"name", "total", "matches"}]."""
    found = []
    for match in matches:
        name = match["week"]["name"] if match["week"] else "Outside the season of this league"
        if not found or found[-1]["name"] != name:
            found.append({"name": name, "matches": [], "total": 0})
        found[-1]["matches"].append(match)
        found[-1]["total"] = round(found[-1]["total"] + match["total"], 2)
    return found


def _this_week(season, story):
    """(name of the week, their points in it), if a week is being played."""
    week = week_facts.current_week(season)
    if week is None or week["state"] not in ("in play", "provisional"):
        return None
    paid = [match["total"] for match in story["matches"] if match["week"] and match["week"]["week_no"] == week["week_no"]]
    return {"name": week["name"], "points": round(sum(paid), 2), "played": bool(paid)}


def _next_matches(season, person):
    """Their next matches, also those of later weeks. None for somebody who is not in a line-up."""
    if not person["in_pool"]:
        return None
    to_come = [match for week in season["weeks"] for match in player_facts.matches_of(person["plays_for"], week["matches"])]
    return [{"against": match["against"], "best_of": match["best_of"],
             "at": soon(match["starts_at"]) or helpers.day(match["match_date"])} for match in to_come[:NEXT_MATCHES]]


def _history(league_id, item, season):
    """Who has had them, in sentences, the newest first."""
    names = {row["team_id"]: "You" if row["team_id"] == season["me"] else season["managers"].get(row["team_id"]) or row["name"]
             for row in season["table"]}
    said = {"draft": "{} drafted them", "add": "{} added them", "claim": "{} won the claim for them", "trade": "{} got them in a trade",
            "commissioner": "{} got them from the league's admin", "left": "{} let them go"}
    return [{"day": one["day"], "text": said[one["how"]].format(names.get(one["team_id"], "A team"))}
            for one in player_facts.ownership(league_id, item)]
