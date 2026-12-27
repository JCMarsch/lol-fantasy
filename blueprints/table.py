"""The league table, and the fixtures with the way through the playoffs."""

from flask import flash, g, redirect, render_template, request, url_for

from blueprints._league import commissioner_required, league_blueprint
from blueprints._reading import bout, face, my_season, nothing_known, progress
from database import screens
from helpers import day, kit, ordinal
from services import headlines, matchups, schedule, week_facts

bp = league_blueprint("table", __name__)


# ── The table ────────────────────────────────────────────────────────────────

@bp.get("/table")
def index():
    """Now, or with ?as=projected as it will stand if this week ends as projected."""
    season = my_season()
    if not season["table"]:
        return render_template("table/empty.html")
    week = week_facts.current_week(season)
    everybody = week_facts.line_ups(season, week) if week else {}
    expected = week_facts.expected_points(season, week, everybody) if _can_look_ahead(season, week) else None
    is_projected = request.args.get("as") == "projected" and expected is not None
    rows = _table_if(season, week, expected) if is_projected else season["table"]
    _add_details(season, rows)

    this_week = [one for one in season["matchups"] if week and one["week_no"] == week["week_no"]]
    return render_template(
        "table/index.html", season=season, week=week, rows=rows, is_projected=is_projected, can_project=expected is not None,
        headline=_headline(season, week, rows, is_projected), say=_say(season, week, expected, is_projected),
        after=_after(season), same_number=len({_played(row) for row in rows}) == 1,
        best=screens.best_players(g.league["id"]), news=_news(season), progress=progress(week) if week else "",
        cards=[card for card in (bout(season, week, everybody, one) for one in this_week) if card])


def _can_look_ahead(season, week):
    """Only a week that still counts for the table can change it, and only once its matches are known."""
    return bool(week) and not nothing_known(week) and g.league["status"] == "active" and (season["by_points"] or week["kind"] == "regular")


def _table_if(season, week, expected, winner=None):
    """The table with the expected points of this week. Every row knows how many places it moves: 2 = two up."""
    table = matchups.standings_if(g.league["id"], week["week_no"], expected, winner)
    week_facts.name_people(table, season["managers"], season["me"])
    now = {row["team_id"]: row["place"] for row in season["table"]}
    for row in table:
        row["moves"] = now[row["team_id"]] - row["place"]
    return table


def _played(row):
    return row["won"] + row["drawn"] + row["lost"]


def _add_details(season, rows):
    """The last five results of every team, and how far it is behind the first."""
    ended = [one for one in season["matchups"] if one["kind"] == "regular" and one["is_final"]]
    for row in rows:
        letters = []
        for one in ended:
            if row["team_id"] in (one["home_team_id"], one["away_team_id"]):
                letters.append("D" if one["winner_team_id"] is None else "W" if one["winner_team_id"] == row["team_id"] else "L")
        row["last_five"] = letters[-5:]
        row["behind"] = headlines.gap_of(rows[0]["points"], row["points"])


def _regular_part_is_over(season):
    return bool(season["regular_weeks"]) and all(week["state"] == "final" for week in season["regular_weeks"])


def _after(season):
    """"Table after week 5", or "" before the first result."""
    closed = week_facts.last_closed(season)
    return f"Table after {headlines.in_a_sentence(closed['name'])}." if closed else ""


def _headline(season, week, rows, is_projected):
    champion = g.league["champion_team_id"]
    if champion or g.league["status"] == "complete":
        return headlines.finished(rows, season["me"], champion)
    if is_projected:
        return headlines.projected_place(rows, season["me"], week["name"], season["places"])
    played = bool(season["points"]) if season["by_points"] else any(_played(row) for row in rows)
    return headlines.table_now(rows, season["me"], season["places"], played, _regular_part_is_over(season))


def _say(season, week, expected, is_projected):
    """The sentence under it: how you ended, how far away the others are, or what this week is worth."""
    if g.league["champion_team_id"] or g.league["status"] == "complete":
        return f"{headlines.place_at_the_end(season['table'], season['me'])}." if season["me"] else ""
    if is_projected:
        return "The arrows show who moves, and by how many places."
    if not season["me"]:
        return ""
    if season["by_points"]:
        return headlines.running_table(season["table"], season["me"]) if season["points"] else ""
    if _regular_part_is_over(season):
        return "The playoffs decide the rest." if season["places"] else ""
    return _what_if(season, week, expected)


def _what_if(season, week, expected):
    matchup = week_facts.matchup_of(season, week["week_no"], season["me"]) if week else None
    if not matchup or expected is None or matchup["is_final"]:
        return ""
    opponent = matchup["away_team_id"] if matchup["home_team_id"] == season["me"] else matchup["home_team_id"]
    places = []
    for winner in (season["me"], opponent):
        table = _table_if(season, week, expected, winner)
        places.append(next(row["place"] for row in table if row["team_id"] == season["me"]))
    name = next(row["who"] for row in season["table"] if row["team_id"] == opponent)
    return headlines.what_if(name, *places)


def _news(season, how_many=3):
    """The latest moves and trades in this league, the newest first."""
    who = {row["team_id"]: row["who"] for row in season["table"]}
    news = []
    for move in screens.latest_moves(g.league["id"], how_many):
        number = move["add_player_id"] or move["drop_player_id"]
        item = ("player", number) if number else ("team", move["add_pro_team_id"] or move["drop_pro_team_id"])
        news.append({"at": move["at"], "team_id": move["fantasy_team_id"], "item": item,
                     "text": f"{who[move['fantasy_team_id']]} {_what_moved(move)}"})
    for trade in screens.latest_trades(g.league["id"], how_many):
        names = screens.trade_names(g.league["id"], trade["id"])
        ours, theirs = (headlines.listing(names.get(trade[side], ["nothing"]), 4) for side in ("from_team_id", "to_team_id"))
        news.append({"at": trade["at"], "team_id": trade["from_team_id"], "item": None,
                     "text": f"{who[trade['from_team_id']]} traded {ours} to {_you(who[trade['to_team_id']])} for {theirs}"})
    return sorted(news, key=lambda one: one["at"], reverse=True)[:how_many]


def _what_moved(move):
    if not move["arrives"]:
        return f"dropped {move['leaves']}"
    text = f"{'claimed' if move['kind'] == 'claim' else 'added'} {move['arrives']}"
    return f"{text}, dropped {move['leaves']}" if move["leaves"] else text


def _you(who):
    return "you" if who == "You" else who


# ── Fixtures ─────────────────────────────────────────────────────────────────

@bp.get("/fixtures")
def fixtures():
    """The weeks from now on, or with ?view=results those that are over."""
    season = my_season()
    current = week_facts.current_week(season)
    past = [week for week in season["weeks"] if current is None or week["week_no"] < current["week_no"]]
    coming = [week for week in season["weeks"] if week not in past]
    view = "results" if past and (not coming or request.args.get("view") == "results") else "next"
    return render_template(
        "table/fixtures.html", season=season, view=view, both=bool(past and coming),
        weeks=[_week_card(season, week) for week in (reversed(past) if view == "results" else coming)],
        mine=[_my_week(season, week) for week in season["weeks"]] if season["me"] else [],
        say=_who_i_meet(season, current), champion=_face_of(season, current), doubts=_doubts(season))


def _week_card(season, week):
    title = week["name"] if any(letter.isdigit() for letter in week["name"]) else f"{week['name']}, week {week['week_no']}"
    card = {"week": week, "title": title, "name": headlines.in_a_sentence(week["name"]), "progress": progress(week) if week["state"] == "in play" else "", "rows": [], "say": ""}
    if season["by_points"]:
        card["say"] = _top_scorer(season, week)
        return card
    drawn = [one for one in season["matchups"] if one["week_no"] == week["week_no"]]
    if week["kind"] == "playoff" and not drawn:
        drawn = _undrawn(season, week)
    for one in drawn:
        card["rows"].append({"home": _team(season, week, one, "home"), "away": _team(season, week, one, "away"),
                             "url": url_for("week.one_matchup", week_no=week["week_no"], matchup_id=one["id"])
                             if one["home_team_id"] and one["away_team_id"] else None,
                             "mine": season["me"] is not None and season["me"] in (one["home_team_id"], one["away_team_id"])})
    if not drawn:
        after_the_final = week["kind"] == "playoff" and _playoff_matches(season)
        card["say"] = "The season ends before this week." if after_the_final else "No matchups yet."
    elif week["kind"] == "regular":
        playing = {team_id for one in drawn for team_id in (one["home_team_id"], one["away_team_id"])}
        free = [row["who"] for row in season["table"] if row["team_id"] not in playing]
        if free:
            card["say"] = f"{headlines.listing(free, 99)} {'has' if len(free) == 1 and free[0] != 'You' else 'have'} a bye."
    return card


def _top_scorer(season, week):
    """For a league without matchups: who had the best week."""
    if week["state"] in week_facts.BEFORE:
        return ""
    points = {row["who"]: season["points"].get((week["week_no"], row["team_id"]), {"points": 0})["points"] for row in season["table"]}
    most = max(points.values(), default=0)
    if not most:
        return "Nobody has scored yet."
    best = headlines.listing([who for who, one in points.items() if one == most], 4)
    return f"{best} {'has' if week['state'] == 'in play' and best != 'You' else 'have' if week['state'] == 'in play' else 'scored'} the most, {most:.1f}."


def _team(season, week, matchup, side):
    """One side of a matchup for bands.fixture(). A place that is still open says who will take it."""
    team_id = matchup[f"{side}_team_id"]
    if not team_id:
        return {"kit": None, "name": _who_comes(season, matchup, side), "points": None}
    row = next(one for one in season["table"] if one["team_id"] == team_id)
    points = season["points"].get((week["week_no"], team_id), {"points": 0.0})["points"]
    if matchup["is_final"]:
        points = matchup[f"{side}_points"]
    return {"kit": kit(team_id), "name": row["name"], "who": row["who"],
            "manager": row["who"] if row["who"] != row["name"] else row["manager"] or "Nobody runs it",
            "points": None if week["state"] in week_facts.BEFORE else points}


# ── The playoffs before the teams are known ──────────────────────────────────

def _playoff_matches(season):
    """Every playoff matchup: those in the database, or the empty bracket if they are not drawn yet."""
    drawn = [one for one in season["matchups"] if one["kind"] == "playoff"]
    if drawn or season["places"] < 2:
        return drawn
    return [{"id": one["id"], "round_no": one["round"], "home_team_id": None, "away_team_id": None, "is_final": 0,
             "home_seed": one["home_seed"], "away_seed": one["away_seed"], "next_matchup_id": one["next"], "next_side": one["side"]}
            for one in schedule.bracket(list(range(season["places"])))]


def _undrawn(season, week):
    """The empty matchups of this playoff week. The first playoff week is round 1."""
    playoff_weeks = [one["week_no"] for one in season["weeks"] if one["kind"] == "playoff"]
    round_no = playoff_weeks.index(week["week_no"]) + 1
    return [one for one in _playoff_matches(season) if one["round_no"] == round_no]


def _who_comes(season, matchup, side):
    """"1st after week 7", or "Winner of 4th v 5th"."""
    if matchup[f"{side}_seed"]:
        last = season["regular_weeks"][-1]["name"] if season["regular_weeks"] else "the last week"
        return f"{ordinal(matchup[f'{side}_seed'])} after {headlines.in_a_sentence(last)}"
    before = next((one for one in _playoff_matches(season)
                   if one["next_matchup_id"] == matchup["id"] and one["next_side"] == side), None)
    if before is None:
        return "Not known yet"
    names = {row["team_id"]: row["who"] for row in season["table"]}
    both = [names.get(before[f"{one}_team_id"]) or (ordinal(before[f"{one}_seed"]) if before[f"{one}_seed"] else None)
            for one in ("home", "away")]
    return f"Winner of {both[0]} v {both[1]}" if all(both) else "Winner of the round before"


def _doubts(season):
    """For the commissioner: a corrected result that would have sent another team into a round that has begun."""
    if g.member["role"] != "commissioner" or g.league["status"] == "complete":
        return []
    names = {row["team_id"]: row["name"] for row in season["table"]}
    return [{"now": names.get(seat["now"], "Nobody"), "should_be": names.get(seat["should_be"], "Nobody"),
             "week": week_facts.week_at(season, seat["week_no"])["name"]} for seat in matchups.seats_in_doubt(g.league["id"])]


@bp.post("/fixtures/seats")
@commissioner_required
def seat_again():
    changed = matchups.seat_again(g.league["id"], g.user["id"])
    flash("The playoffs were changed." if changed else "There was nothing to change.")
    return redirect(url_for("table.fixtures"))


# ── Your season ──────────────────────────────────────────────────────────────

def _my_week(season, week):
    """One line of "Your season": who, how it ended and the points."""
    line = {"week": week, "who": "", "result": "", "score": "", "say": ""}
    has_begun = week["state"] not in week_facts.BEFORE
    if season["by_points"]:
        mine = season["points"].get((week["week_no"], season["me"]), {"points": 0.0})["points"]
        line["score" if has_begun else "say"] = f"{mine:.1f}" if has_begun else f"Starts {day(week['first_day'])}"
        return line
    matchup = week_facts.matchup_of(season, week["week_no"], season["me"])
    if not matchup:
        if week["kind"] == "regular" and any(one["week_no"] == week["week_no"] for one in season["matchups"]):
            line["say"] = "Bye"
        return line
    ours, theirs = ("home", "away") if matchup["home_team_id"] == season["me"] else ("away", "home")
    them = _team(season, week, matchup, theirs)
    line["who"] = them.get("who") or them["name"]
    if matchup["is_final"]:
        line["result"] = {season["me"]: "Won", None: "Drew"}.get(matchup["winner_team_id"], "Lost")
    if has_begun and them["points"] is not None:
        line["score"] = f"{_team(season, week, matchup, ours)['points']:.1f}\u2013{them['points']:.1f}"
    else:
        line["say"] = f"Starts {day(week['first_day'])}"
    return line


def _who_i_meet(season, current):
    """"Tom now. Beth next, from Wed 19 May." """
    if not season["me"] or season["by_points"] or not current:
        return ""
    following = week_facts.next_week(season, current)
    names = []
    for week in (current, following):
        line = _my_week(season, week) if week else {"who": "", "say": ""}
        names.append("bye" if line["say"] == "Bye" else line["who"])
    if current["state"] in week_facts.BEFORE:            # nothing has begun, so this week is the next one
        return headlines.who_you_meet("", names[0], day(current["first_day"]))
    return headlines.who_you_meet(names[0], names[1], day(following["first_day"]) if following else "")


def _face_of(season, current):
    """The champion at the top of the fixtures: of your opponent's best player, with the opponent's colour."""
    matchup = week_facts.matchup_of(season, current["week_no"], season["me"]) if current else None
    team_id = season["me"]
    if matchup:
        team_id = matchup["away_team_id"] if matchup["home_team_id"] == season["me"] else matchup["home_team_id"]
    if not team_id:
        return {"kit": None, "champion": ""}
    return {"kit": kit(team_id), "champion": face(team_id)}
