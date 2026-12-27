"""What the pages about players need to know, worked out once for everybody who can be on a fantasy team.

    board(league_id, now, team_id)      everybody: who has them, their form, and whether they would help this team
    swaps(board)                        for each of your players, who is free and clearly better
    story(league_id, item, now, weeks)  one player or pro team: every match and the best game
    season_figures(...)                 the same season as averages, beside those of everybody with that role

Every number comes from this league's own rules, through services/projections.py and services/scoring.py. That is
why a player has the same average on every page.
"""

from datetime import date, timedelta

from database import moves as stored_moves
from database import screens
from services import moves, projections, rosters, rules, scoring, week_facts

WORTH_IT = 5            # points a week. A swap that is expected to bring less is not worth suggesting
CHART_GAMES = 10
ROLES = (*rules.ROLES, "Team")
NOT_PLAYED = {"points": None, "average": None, "last": [], "games": 0, "sure": "guess"}


# ── Everybody ────────────────────────────────────────────────────────────────

def board(league_id, now, team_id=None, leaves=None):
    """{"people": {item: person}, "situation", "week", "matches"}.

    week = the one that a move made now counts for. None as long as no matches are known in it: everybody would be
    projected 0.0, and that says nothing. situation["week"] is there all the same.

    leaves = one of this team's own, if everybody has to be compared with that one and no other. A person is a dict:

    item, name, role, short, pro_name    who it is. short = the pro team's short name
    in_pool        False for somebody on a team who can't be added any more: benched, or their pro team is out
    owner, slot    the fantasy team that has them, and the place they hold there. None for nobody
    settled_at     when claims for them are settled, or None if they are not on waivers
    asked          True if this team has already asked for them
    average, last, games, sure           as projections.details() gives them
    last3          the average of the last three games, or None if there are fewer
    projected      the points expected in `week`, or None if no week is known
    upcoming       the matches of that week, each with "against"
    gain, instead_of    for somebody who isn't yours: what they would add, and the one of yours who would go for that.
                   gain is None if there is nobody to compare with. instead_of is None if a place is empty
    """
    people = {person["item"]: person for person in _everybody(league_id)}
    situation = moves.situation(league_id, now)
    week = situation["week"] if situation else None
    found = {"people": people, "situation": situation, "week": week, "team_id": team_id, "matches": []}
    if not screens.has_rules(league_id):
        return found

    facts = projections.details(league_id, list(people), form_day(league_id, now))
    for item, person in people.items():
        person.update(facts[item], last3=last_three(facts[item]))
    if week:
        _add_the_week(league_id, found)
    if situation:
        _add_waivers(league_id, people, now)
        if team_id:
            _add_what_you_asked(league_id, people, team_id)
            _compare_with_yours(league_id, found, leaves)
    if week and not found["matches"]:
        _forget_the_week(found)
    return found


def _forget_the_week(found):
    """Who would go for whom stays: that depends on the roles and not on the matches."""
    found["week"] = None
    for person in found["people"].values():
        person.update(projected=None, gain=None)


def after_today(now):
    """The day to ask projections.details() for if today's games have to be in it."""
    return _day_after(now[:10])


def form_day(league_id, now):
    """The same for this league. A finished season stays as it was: games of a later one do not count in it."""
    last_day = screens.last_day_of_a_finished_season(league_id)
    return min(after_today(now), _day_after(last_day)) if last_day else after_today(now)


def last_three(facts):
    return round(sum(facts["last"][-3:]) / 3, 2) if len(facts["last"]) >= 3 else None


def _everybody(league_id):
    """The pool, and whoever is still on a fantasy team after leaving it."""
    people = {screens.item_of(row): _person(row) for row in screens.pool(league_id)}
    for row in screens.rosters_now(league_id):
        item = screens.item_of(row)
        if item not in people:
            known = screens.person(league_id, item)
            people[item] = {**_person(known or {**dict(row), "plays_for": None, "pro_name": "", "short_name": ""}),
                            "in_pool": False}
        people[item].update(owner=row["fantasy_team_id"], slot=row["slot"], role=row["role"])
    return people.values()


def _person(row):
    return {"item": screens.item_of(row), "name": row["name"], "role": row["role"], "plays_for": row["plays_for"],
            "short": row["short_name"], "pro_name": row["pro_name"], "in_pool": True, "owner": None, "slot": None,
            "settled_at": None, "asked": False, "projected": None, "upcoming": [], "gain": None, "instead_of": None,
            "last3": None, **NOT_PLAYED}


def _add_the_week(league_id, found):
    """What everybody is expected to score in the week that a move made now counts for, and against whom."""
    week, people = found["week"], found["people"]
    expected = projections.points_of_a_move(league_id, list(people), found["situation"])
    first_day = projections.first_day_of_a_move(found["situation"])
    found["matches"] = [dict(match) for match in screens.matches(league_id, first_day, week["ends_on"])]
    for item, person in people.items():
        person["projected"] = expected[item]
        if person["in_pool"]:                            # somebody who is benched has no match to play
            person["upcoming"] = matches_of(person["plays_for"], found["matches"])


def matches_of(pro_team_id, matches):
    """The matches of a pro team that have not been counted yet, each with "against": "T1"."""
    found = []
    for match in matches:
        if pro_team_id in (match["team_a_id"], match["team_b_id"]) and not week_facts.is_counted(match):
            against = match["short_b"] if pro_team_id == match["team_a_id"] else match["short_a"]
            found.append({**match, "against": against or "?"})
    return found


def _add_waivers(league_id, people, now):
    for row in stored_moves.open_waivers(league_id):
        person = people.get(screens.item_of(row))
        if person:
            person["settled_at"] = moves.settled_at(league_id, row["clears_at"], now)


def _add_what_you_asked(league_id, people, team_id):
    for row in stored_moves.open_moves_of(league_id, team_id):
        person = people.get(stored_moves.item_in(row, "add_"))
        if person:
            person["asked"] = True


# ── Against yours ────────────────────────────────────────────────────────────

def _compare_with_yours(league_id, found, leaves):
    """Whom would a newcomer replace? That depends only on the role, so it is worked out once for each."""
    if not found["week"]:
        return
    slots = found["situation"]["rules"]["season"]["roster"]
    mine = [person for person in found["people"].values() if person["owner"] == found["team_id"]]
    can_go = [person for person in mine if not stored_moves.in_agreed_trade(league_id, person["item"])]
    if leaves:                                           # so an empty place does not count either
        mine_too = [person for person in can_go if person["item"] == leaves]
        places = {role: _place_of(mine_too, role, mine, slots) for role in ROLES}
    else:
        places = {role: _place_for(role, mine, can_go, slots) for role in ROLES}
    for person in found["people"].values():
        has_place, goes = places[person["role"]]
        if person["owner"] == found["team_id"] or not has_place:
            continue
        person["instead_of"] = goes["item"] if goes else None
        person["gain"] = round(person["projected"] - (goes["projected"] if goes else 0), 1)


def _place_for(role, mine, can_go, slots):
    """(is there a place, who of yours would leave it). An empty place first, then the one we expect least of."""
    if _fits(slots, mine, role):
        return True, None
    return _place_of(can_go, role, mine, slots)


def _place_of(can_go, role, mine, slots):
    leaving = [person for person in can_go if _fits(slots, [one for one in mine if one is not person], role)]
    if not leaving:
        return False, None
    return True, min(leaving, key=lambda person: (person["projected"], person["average"] or 0))


def _fits(slots, staying, role):
    """Is there a place for one more person with this role?"""
    return rosters.fit(slots, [(one["item"], one["role"]) for one in staying] + [("newcomer", role)]) is not None


def swaps(found):
    """{your item, or None for an empty place: [free people who are clearly better, best first]}.

    Clearly better: at least 5 points more in the week, more points per game as well, and enough games to say so.
    Whoever you have already asked for is not suggested again, nor somebody whose claim is settled too late."""
    better = {}
    for person in found["people"].values():
        is_free = person["owner"] is None and person["in_pool"] and not person["asked"]
        if not is_free or person["gain"] is None or person["gain"] < WORTH_IT or person["sure"] == "guess":
            continue
        if not _arrives_in_time(person, found["week"]):
            continue
        yours = found["people"].get(person["instead_of"])
        if yours and yours["upcoming"] and (person["average"] or 0) <= (yours["average"] or 0):
            continue                                     # it is only an easier week, not a better player
        better.setdefault(person["instead_of"], []).append(person)
    for options in better.values():
        options.sort(key=lambda person: -person["gain"])
    return better


def _arrives_in_time(person, week):
    """A claim that is settled after the lock counts for the week after. Without a lock it has to be settled before
    the day of their first match."""
    if not person["settled_at"]:
        return True
    if week["locks_at"]:
        return person["settled_at"] <= week["locks_at"]
    return all(person["settled_at"][:10] < match["match_date"] for match in person["upcoming"])


def best_swap(better):
    """(your item or None, the free person) that brings the most, or None if nothing is worth it."""
    pairs = [(yours, options[0]) for yours, options in better.items()]
    return max(pairs, key=lambda pair: pair[1]["gain"], default=None)


# ── One player or pro team ───────────────────────────────────────────────────

def person_of(league_id, item, found, now):
    """The person for a page of their own, also if they can't be on a team at the moment. None if they are not in a
    competition of this league."""
    if item in found["people"]:
        return found["people"][item]
    row = screens.person(league_id, item)
    if row is None:
        return None
    person = {**_person(row), "in_pool": False}
    if screens.has_rules(league_id):
        facts = projections.details(league_id, [item], form_day(league_id, now))[item]
        person.update(facts, last3=last_three(facts))
    return person


def story(league_id, item, now, weeks):
    """Everything they have played this season, or before it if they have not played in it yet:

    games      every game, the oldest first, with its points
    chart      the last ten of them, for the bars
    matches    [{"week", "match_date", "against", "total", "games", "is_long"}], the newest first
    best       the best game, or None
    is_older   True if all this is from before this season
    """
    rows = [dict(row) for row in screens.games_of(league_id, item)]
    is_older = not rows
    if is_older:
        rows = [dict(row) for row in screens.older_games_of(item, form_day(league_id, now))][-projections.LAST_GAMES:]
    if not rows or not screens.has_rules(league_id):
        return {"games": [], "chart": [], "matches": [], "best": None, "is_older": False}
    weights = rules.for_day(league_id, form_day(league_id, now))["scoring"]
    points = game_points(item, rows, weights)
    games = [{**row, "points": paid, "week": week_of(row["match_date"], weeks)} for row, paid in zip(rows, points)]
    return {"games": games, "chart": games[-CHART_GAMES:], "is_older": is_older,
            "matches": [] if is_older else _by_match(league_id, item, games),
            "best": max(games, key=lambda game: game["points"])}


def game_points(item, rows, weights):
    """The points of each game by itself. A pro team's bonus for a match is spread over the games of that match."""
    if item[0] == "player":
        return [scoring.player_points(row, weights) for row in rows]
    return [game["points"] for game in projections.team_points_per_game(item[1], rows, weights)]


def week_of(match_date, weeks):
    """The fantasy week with this day in it, or None."""
    return next((week for week in weeks if week["starts_on"] <= match_date <= week["ends_on"]), None)


def _by_match(league_id, item, games):
    """The games of each match together, with what the match really paid under the rules of that day."""
    found = []
    for game in games:
        if not found or found[-1]["series_id"] != game["series_id"]:
            ours, theirs = scoring.result_for(game["pro_team_id"], game)
            found.append({"series_id": game["series_id"], "week": game["week"], "match_date": game["match_date"],
                          "against": game["against"], "state": game["state"], "ours": ours, "theirs": theirs, "games": []})
        found[-1]["games"].append(game)
    for match in found:
        lines = week_facts.game_lines(item, match["games"], rules.for_day(league_id, match["match_date"]))
        match["total"] = round(sum(line["points"] for line in lines), 2)
        match["is_long"] = any(line.get("share", 1) < 1 for line in lines)
    return found[::-1]


# ── This season, against the average for the role ────────────────────────────

def season_figures(league_id, item, role, games, now):
    """{"points": {"value", "usual"}, "kills": ...}: what they do in an average game, and beside it the average of
    everybody with this role in the league's competitions. A figure that the source never gave is None, and a game
    with a blank in it does not count for the points, just as in services/projections.py."""
    weights = rules.for_day(league_id, form_day(league_id, now))["scoring"]
    others = [dict(row) for row in screens.games_of_role(league_id, role)]
    whole = [game for game in games if _is_whole(game, item[0])]
    others_whole = [row for row in others if _is_whole(row, item[0])]
    figures = {"points": _figure([game["points"] for game in whole], _points_of_role(others_whole, weights, item[0]))}
    for key in ("kills", "deaths", "assists", "cs") if item[0] == "player" else ("barons", "dragons"):
        figures[key] = _figure(_known(games, key), _known(others, key))
    return figures


def _is_whole(row, kind):
    """Has the source given every figure of this game that brings points?"""
    stats = scoring.PLAYER_STATS if kind == "player" else scoring.TEAM_STATS
    return all(row[stat] is not None for stat in stats)


def _points_of_role(rows, weights, kind):
    if kind == "player":
        return [scoring.player_points(row, weights) for row in rows]
    found = []
    for pro_team_id in {row["pro_team_id"] for row in rows}:
        its_games = [row for row in rows if row["pro_team_id"] == pro_team_id]
        found += game_points(("team", pro_team_id), its_games, weights)
    return found


def _known(rows, key):
    """A figure that the source has not given is left out. It is not a 0."""
    return [row[key] for row in rows if row[key] is not None]


def _figure(values, usual):
    return {"value": _mean(values), "usual": _mean(usual)}


def _mean(numbers):
    return sum(numbers) / len(numbers) if numbers else None


# ── Who has had them ─────────────────────────────────────────────────────────

def ownership(league_id, item):
    """[{"day", "team_id", "how"}], the newest first. how = draft, add, claim, trade or commissioner when somebody got
    them, and "left" when they went back to everybody. Moving to another place on the same team is no news."""
    spells = screens.ownership(league_id, item)
    news = []
    for spell, following in zip(spells, [*spells[1:], None]):
        if spell["how"] != "moved":
            news.append({"day": spell["from_date"], "team_id": spell["fantasy_team_id"], "how": spell["how"]})
        goes_on = following and following["from_date"] <= _day_after(spell["to_date"])
        if spell["to_date"] and not goes_on:
            news.append({"day": _day_after(spell["to_date"]), "team_id": spell["fantasy_team_id"], "how": "left"})
    return news[::-1]


def _day_after(day):
    return str(date.fromisoformat(day) + timedelta(days=1)) if day else ""
