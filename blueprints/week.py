"""This week: your matchup, player against player. Also any other week, and the matchup of two others."""

from flask import abort, g, render_template

from blueprints._league import league_blueprint
from blueprints._reading import (bout, day_and_time, face, figure, is_last_match, local_time, my_season, nothing_known, now, progress,
                                 said, soon)
from database import screens
from helpers import kit, lean, page_url
from services import draft, headlines, matchups, moves, week_facts

bp = league_blueprint("week", __name__)

SHORT_NAME = 8                                           # a pro team's full name if it is no longer than this


@bp.get("/")
def index():
    """The week that is on now. Before the season the way to the draft, after it who won."""
    if g.league["status"] in ("setup", "drafting"):
        real_draft = draft.real_draft(g.league["id"])
        return render_template("week/before.html", draft_at=screens.draft_time(g.league["id"]),
                               draft_is_on=bool(real_draft) and real_draft["status"] in ("running", "paused"))
    season = my_season()
    week = week_facts.current_week(season)
    if week and g.league["status"] != "complete" and not g.league["champion_team_id"]:
        return _show(season, week)
    return _season_over(season)


@bp.get("/week/<int:week_no>")
def one_week(week_no):
    season = my_season()
    week = week_facts.week_at(season, week_no)
    if not week:
        abort(404)
    return _show(season, week)


@bp.get("/week/<int:week_no>/<int:matchup_id>")
def one_matchup(week_no, matchup_id):
    """The matchup of any two teams. season["matchups"] holds only those of this league."""
    season = my_season()
    week = week_facts.week_at(season, week_no)
    matchup = next((one for one in season["matchups"] if one["id"] == matchup_id and one["week_no"] == week_no), None)
    if not week or not matchup:
        abort(404)
    if not matchup["home_team_id"] or not matchup["away_team_id"]:
        return _show_alone(season, week)
    return _show_matchup(season, week, matchup)


def _show(season, week):
    matchup = week_facts.matchup_of(season, week["week_no"], season["me"])
    if matchup and matchup["home_team_id"] and matchup["away_team_id"] and not season["by_points"]:
        return _show_matchup(season, week, matchup)
    return _show_alone(season, week)


# ── Two teams ────────────────────────────────────────────────────────────────

def _show_matchup(season, week, matchup):
    everybody = week_facts.line_ups(season, week)
    left, right = week_facts.both_sides(season, week, everybody, matchup)
    week_facts.add_games(season, week, left)
    week_facts.add_games(season, week, right)
    key = figure(week["state"])
    others = [one for one in season["matchups"] if one["week_no"] == week["week_no"] and one["id"] != matchup["id"]]

    return render_template(
        "week/matchup.html", season=season, week=week, matchup=matchup, left=left, right=right, key=key,
        mine=left["team_id"] == season["me"], ln=lean(left[key], right[key]), pair=week_facts.widest(left, right, key),
        headline=said(season, week, matchup, left, right), more=_more(season, week, left, right),
        results=_results(season, week, matchup, left, right),
        rows=[_row(week, a, b, left, right) for a, b in zip(left["slots"], right["slots"])],
        differences=_differences(week, left, right), coming=_coming(week, left, right),
        others=[card for card in (bout(season, week, everybody, one) for one in others) if card],
        before=week_facts.next_week(season, week, -1), after=week_facts.next_week(season, week),
        # The sentence under the headline says it already if no matches are known
        progress="" if nothing_known(week) else progress(week, short=True), nothing_known=nothing_known(week),
        waiting=None if week["state"] == "final" else _waiting(season, left))


def _more(season, week, left, right):
    """The sentence under the headline."""
    waiting = len(week["matches"]) - len(week["counted"])
    coming = _coming(week, left, right)
    next_match = next((match for match in coming if match["ours"] or match["theirs"]), None)
    # A team without any score is not in season["points"], and it was beaten all the same.
    others = [season["points"].get((week["week_no"], row["team_id"]), {"points": 0.0})["points"] for row in season["table"]
              if row["team_id"] not in (left["team_id"], right["team_id"])]
    locked = moves.locked_until(g.league["id"], now())      # by the week before, if this one has not begun
    return headlines.matchup_more(
        week["state"], left, right, {**week, "waiting": waiting, "next": next_match, "opens_at": locked}, soon,
        others=others, gaps=left["is_partial"] or right["is_partial"])


def _coming(week, left, right):
    """The matches that are not counted yet, with the names of both sides' players in them."""
    found = []
    for match in week["matches"]:
        if week_facts.is_counted(match):
            continue
        start = match["starts_at"]
        found.append({"match": match, "start": start, "day": day_and_time(match)[0], "time": day_and_time(match)[1],
                      "begun": match["state"] != "scheduled" or bool(start and start <= now()),
                      "games": match["games"], "ours": _names_in(match, left), "theirs": _names_in(match, right)})
    return found


def _names_in(match, one_side):
    return [_short(player) for player in one_side["left"] if match["id"] in [other["id"] for other in player["upcoming"]]]


def _results(season, week, matchup, left, right):
    """What stands under each score: ["Won", "Lost"], or "" where there is nothing to say yet."""
    if week["state"] != "final" or not matchup["is_final"]:
        return ["", ""]
    if matchup["winner_team_id"] is None:
        return ["Draw", "Draw"]
    words = ("Champion", "Runner-up") if is_last_match(season, matchup) else ("Won", "Lost")
    return [words[0] if one["team_id"] == matchup["winner_team_id"] else words[1] for one in (left, right)]


def _row(week, ours, theirs, left, right):
    """One slot for the band of two players, and what opens under it."""
    return {"slot": ours["slot"], "left": _half(week, ours, left), "right": _half(week, theirs, right),
            "players": ours["players"] + theirs["players"]}


def _when_they_play(starts):
    """"Wed 11:00, Sat 09:00". There is little room beside a player, so with three matches only the days stand here.
    No dates either: the page says which week it is, and what opens under the row gives both."""
    if len(starts) == 1:
        return soon(starts[0])
    return ", ".join(f"{local_time(start):%a %H:%M}" if len(starts) == 2 else f"{local_time(start):%a}" for start in starts)


def _half(week, slot, one_side):
    """One player in the shape that bands.pair() wants."""
    state = week["state"]
    half = {"kit": kit(one_side["team_id"]), "item": None, "name": "Nobody", "points": None, "projected": None, "say": ""}
    if not slot["players"]:
        return half
    player = slot["players"][-1]
    games = sum(one["games"] for one in slot["players"])
    upcoming = player["upcoming"]
    # Rounded as they are shown, so that the difference on the band is the one a reader would work out.
    points = None if slot["points"] is None else round(slot["points"], 1)
    half.update(item=player["item"], name=_short(player), points=points, projected=round(slot["projected"], 1))
    if nothing_known(week):
        half["projected"] = None
    elif state in week_facts.BEFORE:
        nothing = "Not in a line-up" if player["benched"] else "No match this week"
        half["say"] = "v " + ", ".join(match["against"] for match in upcoming) if upcoming else nothing
        half["next"] = _when_they_play([match["starts_at"] for match in upcoming if match["starts_at"]])
    elif upcoming and state == "in play":
        half["say"] = f"{slot['projected']:.1f} proj"
        half["next"] = ", ".join(f"{soon(match['starts_at'])[:3]} v {match['against']}".strip() for match in upcoming)
    elif upcoming:                                       # the week is over, and its statistics are on their way
        half["say"] = "Waiting"                          # short, or it does not fit beside the role on a phone
    elif games:
        half["say"] = "1 game" if games == 1 else f"{games} games"
    else:
        half["say"] = "Did not play"
    if len(slot["players"]) > 1:
        half["next"] = "After " + headlines.listing([_short(one) for one in slot["players"][:-1]])
    return half


def _short(player):
    return player["full_name"] if len(player["full_name"]) <= SHORT_NAME else player["name"]


def _differences(week, left, right):
    """Slot by slot, once the week is over. They add up to the difference of the two scores."""
    if week["state"] not in ("provisional", "final"):
        return []
    found = []
    for ours, theirs in zip(left["slots"], right["slots"]):
        names = [headlines.listing([_short(player) for player in slot["players"]]) or "Nobody" for slot in (ours, theirs)]
        found.append({"slot": ours["slot"], "names": " v ".join(names),
                      "points": headlines.gap_of(ours["points"], theirs["points"])})
    return found


def _waiting(season, left):
    """What waits for you: trade offers to answer, and moves that have not happened yet."""
    if not g.team or left["team_id"] != season["me"] or g.league["status"] == "complete":
        return None
    offers = []
    for trade in screens.offers_to(g.league["id"], g.team["id"]):
        names = screens.trade_names(g.league["id"], trade["id"])
        offers.append({"kit": kit(trade["from_team_id"]), "url": page_url("trades.show", trade_id=trade["id"]),
                       "who": season["managers"].get(trade["from_team_id"]) or trade["from_name"],
                       "gives": headlines.listing(names.get(trade["from_team_id"], []), 4),
                       "gets": headlines.listing(names.get(g.team["id"], []), 4)})
    lined_up = []
    for move in screens.moves_waiting(g.league["id"], g.team["id"]):
        item = ("player", move["add_player_id"]) if move["add_player_id"] else ("team", move["add_pro_team_id"])
        lined_up.append({**move, "item": item})
    return {"offers": offers, "moves": lined_up, "opens_at": moves.locked_until(g.league["id"], now()),
            "claims_at": moves.next_claims(g.league["id"], now())}


# ── One team, or none ────────────────────────────────────────────────────────

def _show_alone(season, week):
    """A running table, a bye, a playoff round without you, or somebody who has no team."""
    everybody = week_facts.line_ups(season, week)
    mine = week_facts.side(season, week, everybody, season["me"])
    key = figure(week["state"])
    if season["by_points"]:
        ranking = _ranking(season, week, everybody, key)
        title, say = _running_words(season, week, ranking)
    else:
        ranking = []
        following = week_facts.next_week(season, week)
        title, say = headlines.week_alone(_why_alone(season, week), week["name"], following["name"] if following else "")
    this_week = [one for one in season["matchups"] if one["week_no"] == week["week_no"]]
    return render_template(
        "week/alone.html", season=season, week=week, key=key, title=title, say=say, ranking=ranking, mine=mine, champion=face(season["me"]),
        nothing_known=nothing_known(week),
        slots=[{"slot": slot["slot"], **_half(week, slot, mine)} for slot in mine["slots"]] if mine else [],
        cards=[card for card in (bout(season, week, everybody, one) for one in this_week) if card],
        before=week_facts.next_week(season, week, -1), after=week_facts.next_week(season, week), progress=progress(week, short=True))


def _why_alone(season, week):
    this_week = [one for one in season["matchups"] if one["week_no"] == week["week_no"]]
    if week["kind"] == "playoff":
        playoffs = [one for one in season["matchups"] if one["kind"] == "playoff"]
        if playoffs and not this_week:
            return "none"                                # a week after the final
        if week_facts.matchup_of(season, week["week_no"], season["me"]):
            return "opponent"                            # you are in it, and your opponent is not known yet
        if not any(one["home_team_id"] and one["away_team_id"] for one in this_week):
            return "early"
        if any(week_facts.matchup_of(season, one["week_no"], season["me"]) for one in playoffs
               if one["week_no"] > week["week_no"]):
            return "through"                             # one of the best, who skip the first round
        return "out" if season["me"] else "watching"
    if not this_week:
        return "none"
    return "bye" if season["me"] else "watching"


def _ranking(season, week, everybody, key):
    """The running table of this week alone."""
    rows = [week_facts.side(season, week, everybody, team["team_id"]) for team in season["table"]]
    rows.sort(key=lambda row: -row[key])
    for number, row in enumerate(rows, 1):
        level = number > 1 and row[key] == rows[number - 2][key]
        row["place"] = rows[number - 2]["place"] if level else number
    return rows


def _running_words(season, week, ranking):
    table_says = headlines.running_table(season["table"], season["me"])
    if not season["me"]:
        return week["name"], "You have no team in this league, so here is everybody."
    if week["state"] in week_facts.BEFORE:
        return week["name"], f"{headlines.place(season['table'], season['me'])} in the table. {table_says}"
    return f"{headlines.place(ranking, season['me'])} this week", f"In the table: {table_says[:1].lower()}{table_says[1:]}"


def _season_over(season):
    """Every week is final, or there are none. Who won, and how it ended for you."""
    champion = g.league["champion_team_id"]
    last_week = next((week for week in reversed(season["weeks"]) if week["state"] == "final"), None)
    if not last_week:
        return render_template("week/before.html", draft_at=None)
    is_over = g.league["status"] == "complete" or champion or matchups.season_is_over(g.league["id"])
    title = headlines.finished(season["table"], season["me"], champion) if is_over else f"{last_week['name']} is final"
    say = "" if is_over else "The next weeks are not known yet."
    if season["me"]:
        where = headlines.place_at_the_end if is_over else headlines.place
        say = f"{where(season['table'], season['me'])} in the table. {say}".strip()
    everybody = week_facts.line_ups(season, last_week)
    this_week = [one for one in season["matchups"] if one["week_no"] == last_week["week_no"]]
    return render_template(
        "week/over.html", title=title, say=say, champion=champion, face=face(champion), week=last_week, season=season,
        cards=[card for card in (bout(season, last_week, everybody, one) for one in this_week) if card])
