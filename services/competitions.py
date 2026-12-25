"""What the site admin does with the pro data, and what the pro matches page reads.

Competitions and their labels, matching unknown names, the draft pool, knocked-out teams,
corrections by hand, and pro standings.

Permission is checked by the pages that call this, not here.
"""

import json
import re
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import clock
from database import connection as db
from database import pro
from services import rules, scoring

KINDS = ("league", "cup", "international")
PLAYER_NUMBERS = ("kills", "deaths", "assists", "cs", "win", "champion")
TEAM_NUMBERS = ("win", "deaths", "barons", "dragons")

# {"hanwha life esports": "HLE"}. No source tells us these, and logos, team colours and cards all go by them.
_FILE = Path(__file__).resolve().parents[1] / "data" / "pro_team_short_names.json"
SHORT_NAMES = {name.lower(): short for name, short in json.loads(_FILE.read_text(encoding="utf-8")).items()}
SHORT_NAME = re.compile(r"[A-Z0-9]{1,5}")

# After this, a result that has not come is left to the daily fetch. A forfeited match never gets statistics.
DAYS_TO_ASK_OFTEN = 4


class CompetitionError(Exception):
    """str(error) is a sentence for the site admin."""


def _now():
    return clock.now_utc().strftime("%Y-%m-%dT%H:%M:%SZ")


def _competition(competition_id):
    row = pro.competition(competition_id)
    if row is None:
        raise CompetitionError("There is no such competition.")
    return row


# ── Competitions and labels ──────────────────────────────────────────────────

def add(code, year, split, name, region, time_zone, kind="league", starts_on=None, ends_on=None,
        lolesports_league_id=None):
    """A new competition. Returns its id. The time zone decides which day a series belongs to."""
    try:
        ZoneInfo(time_zone)
    except (ZoneInfoNotFoundError, ValueError):
        raise CompetitionError(f"{time_zone!r} is not a time zone. Write it like Asia/Seoul.")
    if kind not in KINDS:
        raise CompetitionError(f"The kind is one of {', '.join(KINDS)}.")
    _check_dates(starts_on, ends_on)
    with db.transaction():
        if pro.competition_named(code, year, split):
            raise CompetitionError(f"{code} {year} {split} is there already.")
        return pro.add_competition(code, year, split, name, region, kind, time_zone, starts_on, ends_on,
                                   lolesports_league_id)


def set_dates(competition_id, starts_on, ends_on, confirmed):
    _competition(competition_id)
    _check_dates(starts_on, ends_on)
    pro.set_dates(competition_id, starts_on, ends_on, confirmed)


def _check_day(day):
    """Days are compared as text, so they must all be written the same way."""
    try:
        if str(date.fromisoformat(day)) == day:
            return
    except (TypeError, ValueError):
        pass
    raise CompetitionError(f"{day!r} is not a day. Write it like 2027-04-06.")


def _check_dates(starts_on, ends_on):
    for day in (starts_on, ends_on):
        if day is not None:
            _check_day(day)
    if starts_on and ends_on and ends_on < starts_on:
        raise CompetitionError("The last day is before the first day.")


def map_label(source, label, competition_id):
    """'This source's label means this competition.' The first source mapped is put in charge."""
    _competition(competition_id)
    with db.transaction():
        current = pro.label(source, label)
        was_main = bool(current and current["is_main"] and current["competition_id"] == competition_id)
        pro.set_label(source, label, competition_id, was_main or pro.main_source(competition_id) is None)
        _keep_in_charge(current)


def unmap_label(source, label):
    with db.transaction():
        current = pro.label(source, label)
        pro.set_label(source, label, None, False)
        _keep_in_charge(current)


def _keep_in_charge(before):
    """`before` = a label as it was. If it left a competition where its source was in charge, and that
    source has another label there, the source stays in charge. Otherwise every source would be."""
    if not before or not before["is_main"] or pro.main_source(before["competition_id"]):
        return
    others = pro.labels_of(before["competition_id"], before["source"])
    if others:
        pro.set_label(before["source"], others[0], before["competition_id"], True)


def set_main(source, label):
    """Put the source of this label in charge of its competition."""
    with db.transaction():
        row = pro.label(source, label)
        if row is None or row["competition_id"] is None:
            raise CompetitionError("Say which competition the label is first.")
        pro.clear_main(row["competition_id"])
        pro.set_label(source, label, row["competition_id"], True)


# ── Names nobody has matched yet ─────────────────────────────────────────────

def unmapped():
    """Names the sources used that are not matched, from the latest imports.

    {"teams": [...], "players": [...]}. Each entry has `candidates`: ids of teams or players that
    are written the same way somewhere. They are a suggestion for a person, never used by itself.
    """
    teams, players = {}, {}
    for setting in pro.settings_starting("ingest:"):
        saved = json.loads(setting["value"])
        source, competition_id = saved["source"], saved["competition_id"]
        for name in saved["teams"]:
            if pro.team_id(source, name) is None:
                teams[source, name] = {"source": source, "name": name, "competition_id": competition_id,
                                       "candidates": pro.teams_spelled(name)}
        for entry in saved["players"]:
            if pro.player_id(source, entry["key"]) is None:
                players[source, entry["key"]] = {**entry, "source": source, "competition_id": competition_id,
                                                 "candidates": pro.players_spelled(entry["key"], entry["name"])}
    return {"teams": [teams[key] for key in sorted(teams)], "players": [players[key] for key in sorted(players)]}


def map_team(source, name, pro_team_id):
    if pro.team(pro_team_id) is None:
        raise CompetitionError("There is no such pro team.")
    pro.set_team_name(source, name, pro_team_id)


def map_player(source, key, player_id):
    if pro.player(player_id) is None:
        raise CompetitionError("There is no such player.")
    pro.set_player_name(source, key, player_id)


def new_team(source, name, short_name=None):
    """A team we have never had. Returns its id. Without a short name it gets the one we know, or its full name."""
    with db.transaction():
        if pro.teams_spelled(name):
            raise CompetitionError(f"There is already a team written {name!r}. Match the name to it instead.")
        short_name = short_name or SHORT_NAMES.get(name.lower())
        if short_name is None or pro.team_called(short_name):
            short_name = name                            # never a guess: two teams with one short name would be mixed up
        number = pro.add_team(name, short_name)
        pro.set_team_name(source, name, number)
    return number


def set_short_names(wanted):
    """wanted = {pro team id: "HLE"}. All of them are saved, or none."""
    with db.transaction():
        for team_id, text in wanted.items():
            short_name = text.strip().upper()
            team = pro.team(team_id)
            if team is None:
                raise CompetitionError("There is no such pro team.")
            if short_name in ("", team["short_name"].upper()):          # left as it is
                continue
            if not SHORT_NAME.fullmatch(short_name):
                raise CompetitionError(f"The short name of {team['name']} needs 1 to 5 letters or figures. Nothing was saved.")
            if pro.team_called(short_name):
                raise CompetitionError(f"Another pro team is called {short_name} already. Nothing was saved.")
            pro.set_short_name(team_id, short_name)


def new_player(source, key, name):
    """A player we have never had. Returns his id. Two people may share a name."""
    with db.transaction():
        if pro.player_id(source, key):                   # the button was pressed twice
            raise CompetitionError(f"{name} is matched already.")
        number = pro.add_player(name)
        pro.set_player_name(source, key, number)
    return number


def match_same_spelling():
    """The admin's "accept the obvious ones": match every waiting name that has exactly one candidate.

    A player is left alone if the candidate already has another name in this source, or if two
    waiting names point at him: that can be two people. Returns how many were matched.
    """
    with db.transaction():
        waiting = unmapped()
        done = 0
        for entry in waiting["teams"]:
            if len(entry["candidates"]) == 1:
                map_team(entry["source"], entry["name"], entry["candidates"][0])
                done += 1

        obvious = [entry for entry in waiting["players"]
                   if len(entry["candidates"]) == 1 and not pro.has_name_in(entry["source"], entry["candidates"][0])]
        claims = Counter((entry["source"], entry["candidates"][0]) for entry in obvious)
        for entry in obvious:
            if claims[entry["source"], entry["candidates"][0]] == 1:
                map_player(entry["source"], entry["key"], entry["candidates"][0])
                done += 1
    return done


def add_the_new_ones():
    """The admin's "these are all new": create every waiting team and player that has no candidate.
    Names with a candidate are left for a person to decide. So is a player that two sources brought:
    he is created once, and the other source's name for him then has a candidate.
    Returns how many were created."""
    with db.transaction():
        waiting = unmapped()                             # worked out before anything is created
        done = 0
        for entry in waiting["teams"]:
            if not entry["candidates"]:
                if pro.teams_spelled(entry["name"]):     # 'Gen.G' and 'GEN.G' in one list
                    map_team(entry["source"], entry["name"], pro.teams_spelled(entry["name"])[0])
                else:
                    new_team(entry["source"], entry["name"])
                    done += 1
        source_of = {}                                   # the players created here
        for entry in waiting["players"]:
            if entry["candidates"]:
                continue
            same_name = pro.players_spelled(entry["key"], entry["name"])
            if any(source_of.get(number, entry["source"]) != entry["source"] for number in same_name):
                continue
            source_of[new_player(entry["source"], entry["key"], entry["name"])] = entry["source"]
            done += 1
    return done


# ── The pool and knocked-out teams ───────────────────────────────────────────

def set_player(competition_id, player_id, pro_team_id, role, active=True):
    """By hand. From then on an import leaves this player alone."""
    _competition(competition_id)
    if role not in rules.ROLES:
        raise CompetitionError(f"The role is one of {', '.join(rules.ROLES)}.")
    if pro.player(player_id) is None or pro.team(pro_team_id) is None:
        raise CompetitionError("There is no such player or team.")
    with db.transaction():
        pro.add_competition_team(competition_id, pro_team_id)
        pro.set_pool_row(competition_id, player_id, pro_team_id, role, active, set_by_admin=True)


def let_the_source_decide(competition_id, player_id):
    """Undo set_player's hold: the next import may change him again."""
    row = pro.pool_row(competition_id, player_id)
    if row is None:
        raise CompetitionError("This player is not in this competition.")
    pro.set_pool_row(competition_id, player_id, row["pro_team_id"], row["role"], row["active"], set_by_admin=False)


def knock_out(competition_id, pro_team_id, day):
    """The team's players can no longer be drafted or added. Rosters that have them keep them.

    A person says this: no source states it reliably, and a guess would empty the pool."""
    _in_competition(competition_id, pro_team_id)
    _check_day(day)
    pro.set_out_since(competition_id, pro_team_id, day)


def bring_back(competition_id, pro_team_id):
    _in_competition(competition_id, pro_team_id)
    pro.set_out_since(competition_id, pro_team_id, None)


def _in_competition(competition_id, pro_team_id):
    if pro_team_id not in [row["pro_team_id"] for row in pro.competition_teams(competition_id)]:
        raise CompetitionError("That team is not in this competition.")


def possibly_out(competition_id):
    """Teams with no match left while others still have one. A hint for the admin, nothing more:
    later rounds are often listed before their teams are known."""
    series = pro.series_rows(competition_id)
    to_play = [row for row in series if row["state"] in ("scheduled", "live")]
    if not to_play:
        return []
    busy = {row[side] for row in to_play for side in ("team_a_id", "team_b_id")}
    return [row for row in pro.competition_teams(competition_id)
            if row["pro_team_id"] not in busy and row["out_since"] is None]


# ── Corrections by hand ──────────────────────────────────────────────────────

def correct_player_game(game_id, player_id, **numbers):
    """Put one player's line right, for example correct_player_game(5, 7, kills=4).

    An import never changes a corrected line again. None means "not known". The page of the site admin goes through
    services/corrections.py, which also writes down who corrected what and when.
    """
    _check_numbers(numbers, PLAYER_NUMBERS)
    with db.transaction():
        game = pro.game(game_id)
        line = {row["player_id"]: dict(row) for row in pro.player_lines(game_id)}.get(player_id)
        if line is None:
            raise CompetitionError("This player has no line in that game.")
        pro.save_player_line(game_id, {**line, **numbers, "corrected": 1})
        add_up_deaths(game_id, line["pro_team_id"])
        scoring.queue_day(game["competition_id"], game["match_date"], _now())


def add_up_deaths(game_id, pro_team_id):
    """A team's deaths are its players' deaths, unless the team's own line was corrected."""
    team = {row["pro_team_id"]: dict(row) for row in pro.team_lines(game_id)}.get(pro_team_id)
    if team and not team["corrected"]:
        pro.save_team_line(game_id, {**team, "deaths": pro.team_deaths(game_id, pro_team_id)})


def correct_team_game(game_id, pro_team_id, **numbers):
    """The same for a pro team's line: win, deaths, barons, dragons."""
    _check_numbers(numbers, TEAM_NUMBERS)
    with db.transaction():
        game = pro.game(game_id)
        line = {row["pro_team_id"]: dict(row) for row in pro.team_lines(game_id)}.get(pro_team_id)
        if line is None:
            raise CompetitionError("That team has no line in that game.")
        pro.save_team_line(game_id, {**line, **numbers, "corrected": 1})
        scoring.queue_day(game["competition_id"], game["match_date"], _now())


def remove_corrections(game_id):
    """Let the source decide about this game again, from the next import on."""
    with db.transaction():
        for row in pro.player_lines(game_id):
            pro.save_player_line(game_id, {**dict(row), "corrected": 0})
        for row in pro.team_lines(game_id):
            pro.save_team_line(game_id, {**dict(row), "corrected": 0})


def _check_numbers(numbers, allowed):
    for name, value in numbers.items():
        if name not in allowed:
            raise CompetitionError(f"There is no number called {name}.")
        if name == "champion":
            if not isinstance(value, str):
                raise CompetitionError("The champion is a name, or empty.")
            continue
        if name == "win" and value not in (0, 1):
            raise CompetitionError("Win is 1 or 0.")
        if value is not None and (not isinstance(value, int) or value < 0):
            raise CompetitionError(f"{name} is a whole number, or left blank.")


# ── What the pro matches page reads ──────────────────────────────────────────

def matches(competition_id, first_day="0000-01-01", last_day="9999-12-31"):
    """The series between two days, with team names and `games` = games with statistics."""
    return pro.series_between(competition_id, first_day, last_day)


def match_detail(series_id):
    """{"series": row, "games": [{"game": row, "teams": rows, "players": rows}]}, or None."""
    with db.reading():
        series = pro.series(series_id)
        if series is None:
            return None
        games = [{"game": game, "teams": pro.team_lines(game["id"]), "players": pro.player_lines(game["id"])}
                 for game in pro.games_of_series(series_id)]
    return {"series": series, "games": games}


def standings(competition_id, stage=None):
    """Added up from the finished series, group by group. Teams level on series are ordered by the
    difference in games, then by name; the organiser's own tie-breaks may differ."""
    table = {}
    for row in pro.competition_teams(competition_id):
        table[row["pro_team_id"]] = {"pro_team_id": row["pro_team_id"], "name": row["name"],
                                     "short_name": row["short_name"], "group": row["group_name"],
                                     "series_won": 0, "series_lost": 0, "games_won": 0, "games_lost": 0}
    for series in pro.series_rows(competition_id):
        if series["state"] != "finished" or (stage and series["stage"] != stage):
            continue
        for team, won, lost in ((series["team_a_id"], series["wins_a"], series["wins_b"]),
                                (series["team_b_id"], series["wins_b"], series["wins_a"])):
            if team in table:
                table[team]["games_won"] += won
                table[team]["games_lost"] += lost
                table[team]["series_won"] += won > lost
                table[team]["series_lost"] += lost > won
    return sorted(table.values(), key=lambda t: (t["group"], -t["series_won"], t["series_lost"],
                                                 t["games_lost"] - t["games_won"], t["name"]))


def waiting_for_results(competition_id):
    """Has a match of the last days started two hours ago or more without its result, or finished
    without all its statistics? Then the results job has reason to ask the source often."""
    started_before = (clock.now_utc() - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    since_day = (clock.now_utc() - timedelta(days=DAYS_TO_ASK_OFTEN)).strftime("%Y-%m-%d")
    return bool(pro.waiting_for_results(competition_id, started_before, since_day))
