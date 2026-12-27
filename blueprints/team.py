"""A fantasy team as a hand of cards.

    GET /team               your own: what each card scores this week, and the weakest place with somebody better
    GET /team/<team_id>     somebody else's, to read and to offer a trade

The page changes with the season: before the draft it shows the places to fill, while rosters are open what is
projected, once the matches run the points, and after the final what everybody brought in the whole season.
"""

from flask import abort, g, redirect, render_template, url_for

import helpers
from blueprints._league import league_blueprint
from blueprints._reading import card_time, figure, my_season, nothing_known, now
from database import connection as db
from database import moves as stored_moves
from database import screens
from services import draft, headlines, moves, player_facts, rosters, rules, week_facts

bp = league_blueprint("team", __name__)

BETTER_SHOWN = 2             # how many free players are named under the weakest card


@bp.get("/team")
def index():
    if not g.team:
        return render_template("team/none.html")
    return _show(g.team, is_mine=True)


@bp.get("/team/<int:team_id>")
def show(team_id):
    team = next((one for one in g.teams if one["id"] == team_id), None)
    if team is None:
        abort(404)
    if g.team and team_id == g.team["id"]:
        return redirect(url_for("team.index"))
    return _show(team, is_mine=False)


def _show(team, is_mine):
    with db.reading():                                   # everything on the page is from the same moment
        page = {"team": team, "is_mine": is_mine, "manager": stored_moves.managers(g.league["id"]).get(team["id"])}
        if g.league["status"] in ("setup", "drafting"):
            return render_template("team/draft.html", **page, **_so_far(team["id"]), drafting=_draft_status())
        season = my_season()
        page["record"] = next(row for row in season["table"] if row["team_id"] == team["id"])
        page.update(_by_week(season, team["id"]), games=_season_of(season, team["id"]), by_points=season["by_points"])
        if g.league["status"] == "complete":
            return render_template("team/over.html", **page, **_at_the_end(season, team["id"]))
        page.update(_this_week(season, team["id"], is_mine))
    return render_template("team/show.html", **page)


# ── Before the season ────────────────────────────────────────────────────────

def _draft_status():
    row = draft.real_draft(g.league["id"])
    return row["status"] if row else "lobby"


def _so_far(team_id):
    """The places of a line-up, and who has been drafted into them."""
    league_id = g.league["id"]
    if not screens.has_rules(league_id):
        return {"slots": [], "picked": 0, "starts": None, "people": {}}
    slots = rules.for_day(league_id, "9999-12-31")["season"]["roster"]
    people = player_facts.board(league_id, now())["people"]
    mine = [(item, people[item]["role"]) for item, owner in screens.drafted(league_id).items()
            if owner == team_id and item in people]
    places = rosters.fit(slots, mine) or {}
    return {"slots": [{"slot": slot["slot"], "item": places.get(slot["slot"])} for slot in slots],
            "picked": len(mine), "starts": screens.draft_time(league_id), "people": people}


# ── While it runs ────────────────────────────────────────────────────────────

def _this_week(season, team_id, is_mine):
    league_id = g.league["id"]
    board = player_facts.board(league_id, now(), g.team["id"] if g.team else None)
    situation = board["situation"]
    week = _week_to_show(season, situation)
    page = {"situation": situation, "week": week, "people": board["people"], "next_week": board["week"], "rows": [],
            "tip": None, "asked": [], "offers": [], "matchup": None, "side": None, "other": None, "star": None, "per_game": False}
    if week is None:
        return {**page, "title": "No weeks to play for yet", "say": "The league's admin has not planned the season."}

    everybody = week_facts.line_ups(season, week)
    side = week_facts.side(season, week, everybody, team_id)
    page["side"], page["key"] = side, figure(week["state"])
    page["rows"] = [_row(slot, page["key"], board["people"]) for slot in side["slots"]]
    page["per_game"] = nothing_known(week)
    if page["per_game"]:                                 # nobody is projected anything, so the cards show an average game
        for row in page["rows"]:
            row["number"] = row["facts"]["average"] if row["item"] and row["facts"] else None
    page["matchup"] = week_facts.matchup_of(season, week["week_no"], team_id)
    if page["matchup"]:
        rival = page["matchup"]["away_team_id" if page["matchup"]["home_team_id"] == team_id else "home_team_id"]
        page["other"] = week_facts.side(season, week, everybody, rival)
    best = max((row for row in page["rows"] if row["item"]), key=lambda row: row["number"] or 0, default=None)
    if is_mine:
        page["tip"] = _tip(board, page["rows"])
        page["asked"] = _asked(league_id, team_id)
        page["offers"] = screens.offers_to(league_id, team_id)
        page["title"], page["say"], page["star"] = _headline(week, page, best)
    page["star"] = page["star"] or (best["item"] if best else None)
    return page


def _week_to_show(season, situation):
    """While rosters are open, the week that a move would still count for. Otherwise the one that is being played."""
    if situation and situation["week"] and not situation["locked_until"]:
        return week_facts.week_at(season, situation["week"]["week_no"])
    return week_facts.current_week(season) or (season["weeks"][-1] if season["weeks"] else None)


def _row(slot, key, people):
    """One place of the line-up as a card."""
    row = {"slot": slot["slot"], "item": None, "number": slot[key], "projected": slot["projected"], "before": []}
    if slot["players"]:
        player = slot["players"][-1]
        row.update(item=player["item"], name=player["full_name"], facts=people.get(player["item"]), benched=player["benched"],
                   games=player["games"], before=[one["full_name"] for one in slot["players"][:-1]],
                   upcoming=[{"against": match["against"], "at": card_time(match)}
                             for match in player["upcoming"]])
    return row


def _tip(board, rows):
    """The weakest place, and who is free and clearly better: {"slot", "yours", "options"}. None if nobody is."""
    better = player_facts.swaps(board)
    best = player_facts.best_swap(better)
    if best is None:
        return None
    yours, _ = best
    slot = next((row["slot"] for row in rows if row["item"] == yours), None)
    return {"slot": slot or better[yours][0]["role"], "yours": yours, "options": better[yours][:BETTER_SHOWN]}


def _headline(week, page, best):
    """What matters most now, the line under it, and who that is about. The painting is of that player: None = of
    whoever scores most."""
    week_name = headlines.in_a_sentence(week["name"])
    if page["key"] == "points":
        lead = f"{best['name']} leads it with {helpers.pts(best['number'])}" if best and best["number"] else "Nobody has any points yet"
        return f"Your {week_name} line-up is fixed" if page["situation"]["locked_until"] else f"Your {week_name} line-up", lead, None
    empty = [row["slot"] for row in page["rows"] if not row["item"]]
    if empty:
        return f"{headlines.listing([helpers.role_name(slot) for slot in empty], what='places')} {'is' if len(empty) == 1 else 'are'} empty", \
            "An empty place scores nothing.", None
    if page["per_game"]:
        return f"You're set for {week_name}", "No matches are known for it yet.", None
    idle = [row for row in page["rows"] if not row["upcoming"]]
    if idle:
        why = "Not in their pro team's line-up" if idle[0]["benched"] else f"No match in {week_name}"
        return f"{idle[0]['name']} isn't playing", f"{why}, so no points as things stand.", idle[0]["item"]
    if page["tip"]:
        yours = page["people"][page["tip"]["yours"]]
        return f"{helpers.role_name(page['tip']['slot'])} could be stronger", \
            f"{yours['name']} is projected {helpers.pts(yours['projected'])}", yours["item"]
    if page["asked"]:
        return "Your move is in", "Nobody else who is free would clearly do better. You can still change your mind.", None
    if page["situation"]["locked_until"]:
        return f"Your {week_name} line-up is fixed", "Rosters are locked and nothing has been played yet.", None
    return f"You're set for {week_name}", "Nobody who is free would clearly do better.", None


def _asked(league_id, team_id):
    """Your open moves and claims in words, with when they are settled."""
    found = []
    clears = {row["id"]: row["clears_at"] for row in stored_moves.open_moves_of(league_id, team_id)}
    for row in screens.moves_waiting(league_id, team_id):
        settled = moves.settled_at(league_id, clears[row["id"]], now()) if clears.get(row["id"]) else None
        found.append({**dict(row), "settled_at": settled})
    return found


# ── The season behind it ─────────────────────────────────────────────────────

def _by_week(season, team_id):
    """Points per place and week, for the table with the darker and lighter squares."""
    points = screens.points_by_slot(season["league_id"], team_id)
    played = [week for week in season["weeks"] if any(number == week["week_no"] for number, _ in points)]
    if not played:
        return {"by_week": None}
    order = [slot["slot"] for slot in season["rules"]["season"]["roster"]]
    held = {slot for _, slot in points}
    slots = [slot for slot in order if slot in held] + sorted(held - set(order))
    totals = [season["points"].get((week["week_no"], team_id), {"points": 0})["points"] for week in played]
    return {"by_week": {"weeks": played, "most": max(points.values()) or 1, "totals": totals,
                        "rows": [(slot, [points.get((week["week_no"], slot)) for week in played]) for slot in slots]}}


def _season_of(season, team_id):
    """Every matchup of this team that has two sides, in order."""
    found = []
    for matchup in season["matchups"]:
        sides = [matchup["home_team_id"], matchup["away_team_id"]]
        week = week_facts.week_at(season, matchup["week_no"])
        if team_id not in sides or None in sides or week is None:
            continue
        rival = sides[1] if sides[0] == team_id else sides[0]
        ours, theirs = (season["points"].get((week["week_no"], one), {"points": 0})["points"] for one in (team_id, rival))
        row = next(team for team in season["table"] if team["team_id"] == rival)
        found.append({"id": matchup["id"], "week": week, "rival": rival, "who": row["who"], "ours": ours, "theirs": theirs,
                      "is_final": matchup["is_final"], "winner": matchup["winner_team_id"]})
    return found


def _at_the_end(season, team_id):
    """The last line-up, with what each of them brought this team in the season."""
    points = screens.season_points(season["league_id"], team_id)
    people = player_facts.board(season["league_id"], now())["people"]
    order = [slot["slot"] for slot in season["rules"]["season"]["roster"]]
    rows = [{**person, "number": points.get(person["item"], 0)} for person in people.values() if person["owner"] == team_id]
    rows.sort(key=lambda row: order.index(row["slot"]) if row["slot"] in order else 99)
    champion = g.league["champion_team_id"]
    return {"rows": rows, "total": round(sum(points.values()), 1), "is_champion": champion == team_id,
            "star": max(rows, key=lambda row: row["number"], default={"item": None})["item"]}
