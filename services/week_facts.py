"""What This week, the table and the fixtures show, worked out from the database.

    season(league_id, now, me)                      the whole season: weeks with their state, matchups, points
    week_at(season, week_no)                        one week of it
    current_week(season)                            the week that people want to see now
    line_ups(season, week)                          who holds each slot, what it has and what is still to come
    side(season, week, line_ups, team_id)           one team in one week, with the totals

Everything is in plain dicts, so a page can show it and a test can read it. Times stay in UTC here. The words
come from services/headlines.py.
"""

from collections import defaultdict

from database import projections as stored
from database import screens
from services import matchups, projections, rosters, rules, scoring, weeks

BEFORE = ("open", "locked")                              # nothing of the week has been played yet


# ── The season ───────────────────────────────────────────────────────────────

def season(league_id, now, me=None):
    """Read once for each page. me = the team of the reader, who is called "You".
    A league that has just been made may have no weeks, teams or rules yet."""
    season_rules = _rules(league_id)
    found = {
        "league_id": league_id, "now": now, "rules": season_rules,
        "by_points": bool(season_rules) and season_rules["season"]["format"] == "points",
        "managers": screens.managers(league_id),
        "matchups": [dict(row) for row in screens.matchups(league_id)],
        "points": screens.week_points(league_id),
        "table": matchups.standings(league_id) if season_rules else [],
    }
    name_people(found["table"], found["managers"], me)
    found["me"] = me
    found["places"] = matchups.playoff_teams(season_rules, len(found["table"])) if season_rules else 0
    last_playoff = max((one["week_no"] for one in found["matchups"] if one["kind"] == "playoff"), default=None)
    found["weeks"] = _weeks(league_id, now, matchups.playoff_rounds(found["places"]), last_playoff)
    found["regular_weeks"] = [week for week in found["weeks"] if week["kind"] == "regular"]
    return found


def name_people(table, managers, me):
    """Every row of a table gets "who": the manager's name. The team's name if nobody runs it, if two managers have
    the same name, or if somebody calls themselves You: "Sam leads" has to say which Sam."""
    names = [name.casefold() for name in managers.values()]
    for row in table:
        row["manager"] = manager = managers.get(row["team_id"], "")
        is_clear = manager and manager.casefold() != "you" and names.count(manager.casefold()) == 1
        row["who"] = "You" if row["team_id"] == me else manager if is_clear else row["name"]


def _rules(league_id):
    return rules.for_day(league_id, "9999-12-31") if screens.has_rules(league_id) else None


def _weeks(league_id, now, rounds, last_playoff):
    """Every week with its name, its state and its pro matches. last_playoff = the number of the week of the final,
    or None if the playoffs are not drawn. Weeks after it have no part in them."""
    calendar = [dict(row) for row in screens.calendar(league_id)]
    if not calendar:
        return []
    today = _today(league_id, now)
    by_week = defaultdict(list)
    for match in screens.matches(league_id, calendar[0]["starts_on"], calendar[-1]["ends_on"]):
        for week in calendar:
            if week["starts_on"] <= match["match_date"] <= week["ends_on"]:
                by_week[week["week_no"]].append(dict(match))

    playoff_weeks = [week["week_no"] for week in calendar
                     if week["kind"] == "playoff" and week["week_no"] <= (last_playoff or week["week_no"])]
    is_locked = any(week["locks_at"] and week["locks_at"] <= now < week["unlocks_at"] for week in calendar)
    for week in calendar:
        week["matches"] = by_week[week["week_no"]]
        week["counted"] = [match for match in week["matches"] if is_counted(match)]
        starts = [match["starts_at"] for match in week["matches"] if match["starts_at"]]
        week["first_start"] = min(starts, default=None)
        days = [match["match_date"] for match in week["matches"]]
        week["first_day"], week["last_day"] = min(days, default=week["starts_on"]), max(days, default=week["ends_on"])
        week["state"] = weeks.state(week, now, today, week["first_start"])
        if week["state"] in BEFORE and any(match["state"] in ("live", "finished") for match in week["matches"]):
            week["state"] = "in play"                    # a match began early, or its time was never known
        week["word"] = weeks.word(week["state"], is_locked)
        week["name"] = week["label"]
        if week["week_no"] in playoff_weeks and len(playoff_weeks) == len(rounds):
            week["name"] = rounds[playoff_weeks.index(week["week_no"])]
    return calendar


def _today(league_id, now):
    """Today where the matches are played."""
    return max((rosters.match_date(now, row["time_zone"]) for row in screens.competitions(league_id)), default=now[:10])


def is_counted(match):
    """Finished, and every game of it has its statistics."""
    return match["state"] == "finished" and match["games"] >= match["wins_a"] + match["wins_b"]


def week_at(season, week_no):
    return next((week for week in season["weeks"] if week["week_no"] == week_no), None)


def next_week(season, week, step=1):
    """The week after this one, or before it with step=-1. None at the ends."""
    place = season["weeks"].index(week) + step
    return season["weeks"][place] if 0 <= place < len(season["weeks"]) else None


def current_week(season):
    """The first week that is not final. If it only waits for a late result while the next one has already
    locked, the next one. None if every week is final, or there are no weeks."""
    waiting = [week for week in season["weeks"] if week["state"] != "final"]
    for week, following in zip(waiting, waiting[1:]):
        if week["state"] != "provisional" or following["state"] == "open":
            return week
    return waiting[-1] if waiting else None


def last_closed(season):
    """The last regular week that counts in the table, or None."""
    closed = [week for week in season["regular_weeks"] if week["state"] == "final"]
    return closed[-1] if closed else None


# ── Line-ups ─────────────────────────────────────────────────────────────────

def line_ups(season, week):
    """{team id: [slot, slot, ...]}, in the order of the rules of that week. A slot is a dict:

    slot      "Mid"
    players   everybody who held it in this week, the newest at the end: _player(). Empty = nobody.
    points    what the slot has, or None while nothing is played
    to_come   what it is expected to add
    projected points + to_come
    """
    league_id = season["league_id"]
    spots = _spots(league_id, week)
    expected = {} if week["state"] == "final" else _expected(league_id, week, spots)
    pro_teams = stored.line_ups(league_id)

    held = defaultdict(list)                             # {(team, slot): [player, ...]}
    for spot in spots:
        upcoming = [] if week["state"] == "final" else _matches_of(spot, week, pro_teams)
        held[spot["fantasy_team_id"], spot["slot"]].append(_player(spot, upcoming, expected.get(spot["id"], 0), pro_teams))
    for row in screens.slot_scores(league_id, week["starts_on"], week["ends_on"]):
        _add_score(held[row["fantasy_team_id"], row["slot"]], row, pro_teams)

    names = _slot_names(league_id, week, held)
    return {team["team_id"]: [_slot(name, held[team["team_id"], name]) for name in names] for team in season["table"]}


def _spots(league_id, week):
    """The roster spots that can matter: those that cover a day with a match. If somebody was swapped out
    on Monday and the first match is on Wednesday, he was never part of this week."""
    days = [match["match_date"] for match in week["matches"]] or [week["ends_on"]]
    return [dict(row) for row in screens.roster_spots(league_id, min(days), max(days))]


def _expected(league_id, week, spots):
    """{spot id: points still expected}. Mostly everybody holds his place for the whole week, and then one
    question to services/projections.py answers it for the league. A swap in mid-week needs another."""
    by_days = defaultdict(list)
    first_match = min((match["match_date"] for match in week["matches"]), default=week["ends_on"])
    for spot in spots:
        first = week["starts_on"] if spot["from_date"] <= first_match else spot["from_date"]
        last = min(spot["to_date"] or week["ends_on"], week["ends_on"])
        by_days[first, last].append(spot)
    found = {}
    for (first, last), some in by_days.items():
        points = projections.still_to_come(league_id, [screens.item_of(spot) for spot in some], first, last)
        found.update({spot["id"]: points[screens.item_of(spot)] for spot in some})
    return found


def _matches_of(spot, week, pro_teams):
    """The matches of this week that have not been counted for this fantasy team yet, each with "against": "T1".
    A match that is over is one of them until its statistics are in, because its points are still to come. Somebody
    who is not in his pro team's line-up has none, as in services/projections.py."""
    found = []
    for match in week["matches"]:
        pro_team = spot["pro_team_id"] or pro_teams.get((match["competition_id"], spot["player_id"]))
        in_match = pro_team is not None and pro_team in (match["team_a_id"], match["team_b_id"])
        his_day = spot["from_date"] <= match["match_date"] <= (spot["to_date"] or "9999")
        if in_match and his_day and not is_counted(match):
            against = match["short_b"] if pro_team == match["team_a_id"] else match["short_a"]
            found.append({**match, "against": against or "?"})
    return found


def _player(row, upcoming, to_come, pro_teams):
    item = screens.item_of(row)
    return {"item": item, "name": row["short_name"] if item[0] == "team" else row["name"], "full_name": row["name"],
            "benched": item[0] == "player" and item[1] not in {player_id for _, player_id in pro_teams},
            "points": None, "games": 0, "is_partial": False, "to_come": to_come if upcoming else 0,
            "upcoming": upcoming, "lines": []}


def _add_score(players, row, pro_teams):
    """Put his points beside his name. Somebody can have points without a spot in the old season's records."""
    item = screens.item_of(row)
    player = next((one for one in players if one["item"] == item), None)
    if player is None:
        player = _player(row, [], 0, pro_teams)
        players.insert(0, player)
    player.update(points=row["points"], games=row["games"], is_partial=bool(row["is_partial"]))


def _slot_names(league_id, week, held):
    """The slots of that week's rules, then any others that somebody held."""
    names = [slot["slot"] for slot in rules.for_day(league_id, week["starts_on"])["season"]["roster"]]
    return names + sorted({slot for _, slot in held} - set(names))


def _slot(name, players):
    played = [player["points"] for player in players if player["points"] is not None]
    points = round(sum(played), 2) if played else None
    to_come = round(sum(player["to_come"] for player in players), 1)
    return {"slot": name, "players": _once(players), "points": points, "to_come": to_come,
            "projected": round((points or 0) + to_come, 2)}


def _once(players):
    """Out and back in again within one week is still one player."""
    found = {}
    for player in players:
        found.pop(player["item"], None)
        found[player["item"]] = player
    return list(found.values())


# ── A matchup ────────────────────────────────────────────────────────────────

def side(season, week, all_line_ups, team_id):
    """One team in one week. None for a team that is not known yet."""
    if team_id is None:
        return None
    row = next(team for team in season["table"] if team["team_id"] == team_id)
    stored = season["points"].get((week["week_no"], team_id), {"points": 0.0, "is_partial": False})
    slots = all_line_ups[team_id]
    return {"team_id": team_id, "team": row["name"], "manager": row["manager"], "who": row["who"], "record": row,
            "points": stored["points"], "is_partial": stored["is_partial"], "slots": slots,
            "projected": round(stored["points"] + sum(slot["to_come"] for slot in slots), 2),
            "left": [player for slot in slots for player in slot["players"] if player["upcoming"]]}


def expected_points(season, week, everybody):
    """{team id: its points at the end of this week, as projected}. everybody = line_ups(season, week)"""
    return {team_id: side(season, week, everybody, team_id)["projected"] for team_id in everybody}


def both_sides(season, week, all_line_ups, matchup):
    """(left, right). If the reader plays in it, the reader stands on the left."""
    home, away = (side(season, week, all_line_ups, matchup[f"{one}_team_id"]) for one in ("home", "away"))
    if away and away["team_id"] == season["me"]:
        return away, home
    return home, away


def matchup_of(season, week_no, team_id):
    """The matchup of this team in this week, or None: a bye, or no longer in the playoffs."""
    return next((m for m in season["matchups"] if m["week_no"] == week_no
                 and team_id is not None and team_id in (m["home_team_id"], m["away_team_id"])), None)


def widest(left, right, key):
    """The slot in which two players are furthest apart, for the picture at the top. Both sides need somebody.
    A pro team has no face, so its slot only counts if there is nothing else. None if there is no such slot."""
    def gap(pair):
        a, b = pair
        return abs((a[key] or 0) - (b[key] or 0))

    pairs = [(a, b) for a, b in zip(left["slots"], right["slots"]) if a["players"] and b["players"]]
    people = [(a, b) for a, b in pairs if a["players"][-1]["item"][0] == b["players"][-1]["item"][0] == "player"]
    return max(people or pairs, key=gap, default=None)


# ── Every game of a slot ─────────────────────────────────────────────────────

def add_games(season, week, one_side):
    """Fill player["lines"]: one line per game, with the points it really paid. They add up to his total,
    because a long series is evened out here in the same way as in services/scoring.py."""
    week_rules = rules.for_day(season["league_id"], week["starts_on"])
    args = (season["league_id"], one_side["team_id"], week["starts_on"], week["ends_on"])
    lines = defaultdict(list)
    for row in screens.player_lines(*args):
        lines["player", row["player_id"]].append(dict(row))
    for row in screens.team_lines(*args):
        lines["team", row["pro_team_id"]].append(dict(row))
    for slot in one_side["slots"]:
        for player in slot["players"]:
            player["lines"] = game_lines(player["item"], [line for line in lines[player["item"]]
                                                          if line["slot"] == slot["slot"]], week_rules)


def points_of_game(game, series, week_rules):
    """What one game of a player pays in this league, on the page of a pro match. None without rules."""
    if week_rules is None:
        return None
    share = _share({**series, "stored": series["games"]}, week_rules)
    return round(share * scoring.player_points(game, week_rules["scoring"]), 2)


def _share(series, week_rules):
    """How much of its points a game of this series pays: all of them, or less if the series had more games."""
    played = series["stored"]
    if series["state"] == "finished":
        played = max(series["wins_a"] + series["wins_b"], played)
    return scoring.share_of(week_rules["season"]["series"], series["best_of"], played)


def game_lines(item, games, week_rules):
    """One line per game of a player or a pro team with what it really paid, and one for the bonuses of a match.
    `games` = rows as screens.player_lines() gives them."""
    weights = week_rules["scoring"]
    by_series = defaultdict(list)
    for game in games:
        by_series[game["series_id"]].append(game)
    found = []
    for series in by_series.values():
        first = series[0]
        share = _share(first, week_rules)
        paid = 0
        for game in series:
            if item[0] == "team":
                points = scoring.pro_team_points([{**game, "deaths": None}], 1, weights, share, None)
            else:
                points = share * scoring.player_points(game, weights)
            paid += points
            found.append({**game, "points": round(points, 2), "share": share})
        if item[0] == "team":
            result = scoring.result_for(item[1], first) if first["state"] == "finished" else None
            bonus = scoring.pro_team_points(series, first["best_of"], weights, share, result) - paid
            if round(bonus, 2):
                found.append({"bonus": True, "against": first["against"], "points": round(bonus, 2)})
    return found
