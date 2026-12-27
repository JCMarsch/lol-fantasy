"""What the draft room shows besides the engine's own answer: names and shields, everybody's line-up, the pictures
and colours of all players, and where one can go from there. Used by blueprints/draft.py only."""

import json

from flask import g, url_for

import crests
import helpers
from blueprints._reading import my_season
from cards import card_look, moods_of
from database import screens
from services import draft, projections, rosters, rules, week_facts
from services.draft_board import Board, get_draft, key_of


# ── With every long answer ───────────────────────────────────────────────────

def complete(draft_id, answer):
    """Adds to the engine's answer what the page draws around it."""
    _add_names(answer["teams"])
    answer["plan"] = _plan(draft_id)
    if answer["status"] != "lobby":
        _add_line_ups(draft_id, answer)
    answer["first_up"] = _first_opponent(answer)


def _add_names(teams):
    """Who runs each team, and its shield. "who" is the manager's name, or the team's if that says it better."""
    week_facts.name_people(teams, screens.managers(g.league["id"]), None)
    for team in teams:
        team["kit"] = helpers.kit(team["team_id"])


def _plan(draft_id):
    """How this draft goes: from the league's rules in the lobby, and after kick-off from the copy in the draft."""
    setup = json.loads(get_draft(g.league["id"], draft_id)["setup_json"])
    if not setup:
        league_rules = rules.for_day(g.league["id"], "9999-12-31")
        setup = {"slots": league_rules["season"]["roster"], "draft": league_rules["draft"]}
    return {"rounds": len(setup["slots"]), "order": setup["draft"]["order"], "first_pick": setup["draft"]["first_pick"],
            "pick_seconds": setup["draft"]["pick_seconds"], "away_seconds": setup["draft"]["autopick_countdown"]}


def _add_line_ups(draft_id, answer):
    """Every team's line-up, so the page can say how many others still need a support. The commissioner can pick for
    whoever is up, so they also get the roles that this team can't take now."""
    board = Board(g.league["id"], get_draft(g.league["id"], draft_id))
    answer["line_ups"] = {team["team_id"]: board.line_up(team["team_id"]) for team in answer["teams"]}
    turn = answer["turn_no"]
    if g.member["role"] == "commissioner" and answer["status"] in ("running", "paused") and turn <= len(answer["order"]):
        reasons = {role: board.why_not_role(answer["order"][turn - 1], role) for role in set(board.free.values())}
        answer["blocked_for_them"] = {role: reason for role, reason in reasons.items() if reason}


def _first_opponent(answer):
    """Whom you meet in the first week, for the end of the draft. None once that week has begun."""
    if answer["kind"] != "real" or answer["status"] != "complete" or not g.team or g.league["status"] == "complete":
        return None
    season = my_season()
    week = season["weeks"][0] if season["weeks"] else None
    matchup = week_facts.matchup_of(season, week["week_no"], season["me"]) if week and week["state"] == "open" else None
    if not matchup or not matchup["away_team_id"]:
        return None
    other = matchup["away_team_id"] if matchup["home_team_id"] == season["me"] else matchup["home_team_id"]
    who = next(row["who"] for row in season["table"] if row["team_id"] == other)
    return f"First up: {who}, {helpers.day(week['first_day'])}"


# ── Once, with the page ──────────────────────────────────────────────────────

def data(draft_id, state):
    """Everything the scripts of the room start with."""
    everybody = people(draft_id)
    is_practice = state["kind"] == "mock"
    return {
        "address": url_for("draft.room"),
        "draft": draft_id if is_practice else None,      # goes behind every address as ?draft=
        "may_end": is_practice and get_draft(g.league["id"], draft_id)["created_by"] == g.user["id"],
        "me": g.team["id"] if g.team else None,
        "commissioner": g.member["role"] == "commissioner",
        "season_over": g.league["status"] == "complete",
        "league": g.league["name"],
        "time_zone": g.user["time_zone"],
        "icons": url_for("static", filename="img/icons.svg"),
        "shield": helpers.SHIELD, "crests": crests.for_scripts(),
        "links": _links(),
        "first_matches": _first_matches(),
        "state": state,
        "people": everybody,
        "moods": moods_of([person["look"] for person in everybody]),
        "painted": _whose_painting(state, everybody),
    }


def _links():
    """Where one can go from the room. A page that this site does not have is None, and then there is no button."""
    return {"home": url_for("week.index"), "login": url_for("auth.login"),
            "team": helpers.page_url("team.index") or helpers.page_url("moves.index"),
            "admin": helpers.page_url("manage.index"), "teams": helpers.page_url("manage.teams"),
            "correct": helpers.page_url("manage.rosters")}


def people(draft_id):
    """Everybody in the pool with what the page shows about them, best projected first. "key" is "player:7": with
    ["player", 7] in it, the page's source would look as if it gave away somebody's list."""
    pool = draft.pool_list(g.league["id"], draft_id)
    day = rosters.effective_day(g.league["id"], draft.as_text(draft.now_ms()))
    details = projections.details(g.league["id"], [person["item"] for person in pool], day)
    best_of = {}                                         # {"T1": T1's best player}: the pro team borrows their painting
    for person in pool:
        if person["role"] != "Team":
            best_of.setdefault(person["pro_team"], person["item"])

    found = []
    for person in pool:
        item = person["item"]
        lead = best_of.get(person["pro_team"]) if person["role"] == "Team" else None
        found.append({
            "key": key_of(item), "name": person["name"], "role": person["role"], "pro_team": person["pro_team"],
            "points": person["points"], "average": details[item]["average"], "games": details[item]["games"],
            "look": card_look(item, lead=lead),
        })
    return found


def _whose_painting(state, everybody):
    """The room opens with the painting of whoever you are about to get. static/js/draft-stage.js decides in the same way."""
    if state["status"] == "lobby" or not everybody:
        return None
    mine = [pick["item"] for pick in state["picks"] if g.team and pick["team"] == g.team["id"]]
    if state["status"] == "complete":
        wanted = [item for item in mine if item[0] == "player"] + mine
    else:
        wanted = [state["suggested"]["item"]] if state.get("suggested") else mine[-1:]
    wanted += [pick["item"] for pick in state["picks"][-1:]]
    known = [person["key"] for person in everybody]
    return next((key_of(item) for item in wanted if key_of(item) in known), known[0])


def _first_matches():
    """{"T1": ["Gen.G, Wed 7 Apr"]}: whom each pro team meets in the first week."""
    calendar = screens.calendar(g.league["id"])
    found = {}
    if calendar:
        for match in screens.matches(g.league["id"], calendar[0]["starts_on"], calendar[0]["ends_on"]):
            day = helpers.day(match["match_date"])
            found.setdefault(match["short_a"], []).append(f"{match['name_b']}, {day}")
            found.setdefault(match["short_b"], []).append(f"{match['name_a']}, {day}")
    found.pop(None, None)                                # a side of a match that is not known yet
    return found
