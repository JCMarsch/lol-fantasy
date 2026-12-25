"""What the site admin puts right by hand in the results: one player's line in one game, who won a game, and a
player's pro team and role in a competition.

Every correction is written down with who made it, when, and what was there before, so it can be undone. An import
leaves corrected things alone, see services/ingest.py. The day of the match is scored again in every running league
that plays with it, closed weeks included. A finished season stays as it is.

The oldest correction of a thing can't be undone before the newer ones: what was there before belongs to that order.
"""

import json

import clock
from database import connection as db
from database import corrections as store
from database import pro
from database.leagues import add_log
from helpers import day, role_name, utc_text
from services import competitions, ingest, rules, scoring
from services.competitions import CompetitionError

NUMBERS = {"kills": "kills", "deaths": "deaths", "assists": "assists", "cs": "CS"}
MOST = {"kills": 99, "deaths": 99, "assists": 99, "cs": 2000}      # more than any game has. It catches a slip of the finger


def _now():
    return utc_text(clock.now_utc())


# ── One player in one game ───────────────────────────────────────────────────

def correct_line(game_id, player_id, played_id, numbers, user_id):
    """numbers = {"kills": 3, ...}, None for what nobody knows. played_id = who really played, usually the same
    player. Returns the sentence that is kept."""
    with db.transaction():
        game = _game(game_id)
        lines = {row["player_id"]: dict(row) for row in pro.player_lines(game_id)}
        line = lines.get(player_id)
        if line is None:
            raise CompetitionError("This player has no line in that game.")
        _check(numbers)
        changed = {name: value for name, value in numbers.items() if value != line[name]}
        somebody_else = played_id != player_id
        if not changed and not somebody_else:
            raise CompetitionError("Nothing is different from what is there already.")

        if somebody_else:
            if played_id in lines:
                raise CompetitionError(f"{lines[played_id]['name']} has a line in this game already.")
            if pro.pool_row(game["competition_id"], played_id) is None:
                raise CompetitionError("That player is not in this competition.")
            pro.delete_player_line(game_id, player_id)
            pro.save_player_line(game_id, {**line, "player_id": played_id})
        competitions.correct_player_game(game_id, played_id, **changed)

        name = pro.player(played_id)["name"]
        said = f"{name} played, not {line['name']}" if somebody_else else name
        if changed:
            said += ": " + ", ".join(f"{NUMBERS[one]} {_word(value)} (was {_word(line[one])})" for one, value in changed.items())
        store.add(game["competition_id"], user_id, _now(), said + ".", _as_text(line), game_id=game_id, player_id=player_id,
                  now_player_id=played_id)
        _tell_leagues(game, user_id, f"Corrected by hand, {_which(game)}: {said}.")
    return said + "."


def _check(numbers):
    for name, value in numbers.items():
        if value is not None and not 0 <= value <= MOST[name]:
            raise CompetitionError(f"Too much or too little: {NUMBERS[name]} can be 0 to {MOST[name]}.")


def _word(number):
    return "not known" if number is None else number


def _as_text(line):
    return json.dumps({column: line[column] for column in ingest.PLAYER_COLUMNS})


def _game(game_id):
    game = pro.game(game_id)
    if game is None:
        raise CompetitionError("There is no such game.")
    return game


def _which(game):
    series = pro.series(game["series_id"])
    return f"{series['short_a']} v {series['short_b']} on {day(series['match_date'])}, game {game['game_no']}"


# ── Who won a game ───────────────────────────────────────────────────────────

def correct_winner(game_id, pro_team_id, user_id):
    with db.transaction():
        game = _game(game_id)
        teams = {row["pro_team_id"]: row for row in pro.team_lines(game_id)}
        if pro_team_id not in teams or len(teams) != 2:
            raise CompetitionError("That team did not play in this game.")
        if teams[pro_team_id]["win"]:
            raise CompetitionError("Nothing is different from what is there already.")
        old_winner = next(number for number in teams if number != pro_team_id)
        said = f"{teams[pro_team_id]['name']} won, not {teams[old_winner]['name']}."
        pro.set_winner(game_id, pro_team_id)
        before = {"winner_id": old_winner, "result": _result_before(game["series_id"])}
        store.add(game["competition_id"], user_id, _now(), said, json.dumps(before), game_id=game_id, winner_id=pro_team_id)
        ingest.count_the_result(game["series_id"])
        scoring.queue_day(game["competition_id"], game["match_date"], _now())
        _tell_leagues(game, user_id, f"Corrected by hand, {_which(game)}: {said}")
    return said


def _result_before(series_id):
    """[wins_a, wins_b] as they were before anybody put a winner in this series right."""
    earlier = store.of_winners(series_id)
    if earlier:
        return json.loads(earlier[0]["before_json"])["result"]
    series = pro.series(series_id)
    return [series["wins_a"], series["wins_b"]]


def _put_result_back(series_id, before):
    """The games alone can't say what the result was: often it was right, and only the statistics were wrong. While
    another winner of this series is still put right, or if more games came in, the result follows the games."""
    series = dict(pro.series(series_id))
    if store.of_winners(series_id) or sum(before) != series["wins_a"] + series["wins_b"]:
        ingest.count_the_result(series_id)
    else:
        pro.save_series({**series, "wins_a": before[0], "wins_b": before[1]})


# ── A player's pro team and role ─────────────────────────────────────────────

def correct_player(competition_id, player_id, pro_team_id, role, user_id):
    """For the pool: who drafts or adds him from now on gets him with this team and role. Somebody who has him already
    keeps him in the role he had."""
    with db.transaction():
        old = _pool_row(competition_id, player_id)
        names = {row["pro_team_id"]: row["name"] for row in pro.competition_teams(competition_id)}
        if pro_team_id not in names:
            raise CompetitionError("That team is not in this competition.")
        if role not in rules.ROLES:
            raise CompetitionError(f"The role is one of {', '.join(rules.ROLES)}.")
        if (old["pro_team_id"], old["role"]) == (pro_team_id, role):
            raise CompetitionError("Nothing is different from what is there already.")
        said = (f"{pro.player(player_id)['name']}: {names[pro_team_id]}, {role_name(role)} "
                f"(was {names[old['pro_team_id']]}, {role_name(old['role'])}).")
        competitions.set_player(competition_id, player_id, pro_team_id, role, active=old["active"])
        before = {column: old[column] for column in ("pro_team_id", "role", "set_by_admin")}
        store.add(competition_id, user_id, _now(), said, json.dumps(before), player_id=player_id)
        _tell_all_leagues(competition_id, user_id, f"Corrected by hand: {said}")
    return said


def _pool_row(competition_id, player_id):
    row = pro.pool_row(competition_id, player_id)
    if row is None:
        raise CompetitionError("This player is not in this competition.")
    if ingest.drafting(competition_id):
        raise CompetitionError("A league is drafting from this competition. Teams and roles can change when it is done.")
    return row


# ── Undoing ──────────────────────────────────────────────────────────────────

def undo(correction_id, user_id):
    """Back to what was there before. From the next import on the source decides again."""
    with db.transaction():
        row = store.one(correction_id)
        if row is None or row["undone_at"]:
            raise CompetitionError("That correction was undone already.")
        if correction_id not in newest(store.alive(row["competition_id"])):
            raise CompetitionError("There is a newer correction of the same thing. Undo that one first.")
        before = json.loads(row["before_json"])
        store.set_undone(correction_id, user_id, _now())
        if row["game_id"] is None:
            now = _pool_row(row["competition_id"], row["player_id"])
            pro.set_pool_row(row["competition_id"], row["player_id"], before["pro_team_id"], before["role"], now["active"],
                             before["set_by_admin"])
        elif row["winner_id"]:
            pro.set_winner(row["game_id"], before["winner_id"])
            _put_result_back(_game(row["game_id"])["series_id"], before["result"])
        else:
            _put_line_back(row, before)

        text = f"A correction was undone: {row['said']}"
        if row["game_id"] is None:
            _tell_all_leagues(row["competition_id"], user_id, text)
        else:
            game = _game(row["game_id"])
            scoring.queue_day(game["competition_id"], game["match_date"], _now())
            _tell_leagues(game, user_id, f"A correction was undone, {_which(game)}: {row['said']}")
    return row


def _put_line_back(row, before):
    """The source can have changed the winner since, so the line gets the result its team has now. The team can have
    left the match, if its name was matched wrongly. Then the next import takes the line away."""
    won = {team["pro_team_id"]: team["win"] for team in pro.team_lines(row["game_id"])}
    pro.delete_player_line(row["game_id"], row["now_player_id"])
    pro.save_player_line(row["game_id"], {**before, "win": won.get(before["pro_team_id"], before["win"])})
    competitions.add_up_deaths(row["game_id"], before["pro_team_id"])


def newest(rows):
    """The ids of the corrections that can be undone now. rows = corrections that count, the newest first. In one game
    that is the newest one, whatever it is about, and for a player's team and role the newest of that player."""
    found = {}
    for row in rows:
        thing = ("game", row["game_id"]) if row["game_id"] else ("player", row["player_id"])
        found.setdefault(thing, row["id"])
    return set(found.values())


# ── Who has to know ──────────────────────────────────────────────────────────

def _tell_leagues(game, user_id, text):
    """A line in the history of every league whose points change."""
    for league_id in store.leagues_on_day(game["competition_id"], game["match_date"]):
        add_log(league_id, user_id, "result_corrected", text, _now())


def _tell_all_leagues(competition_id, user_id, text):
    for league_id in store.leagues_following(competition_id):
        add_log(league_id, user_id, "result_corrected", text, _now())
