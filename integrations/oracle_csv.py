"""A match data file in Oracle's Elixir's columns, uploaded by the site admin. The manual route.

A "label" here is league, year and split joined by bars: 'LCK|2027|Cup'.

The file has games but no fixture list. So a series is put together from its games: the same two
teams, game numbers counting up. If the fixture list from another source already has the series,
its result wins over what the games suggest.

The file is read line by line and only the asked-for rows are kept, because the full season
file of all leagues is very large.
"""

import csv
from datetime import datetime, timedelta

from integrations import base

NEEDED = ("gameid", "league", "year", "split", "date", "game", "position", "teamname", "result", "playername")
KEPT = NEEDED + ("playerid", "champion", "kills", "deaths", "assists", "total cs", "barons", "dragons", "gamelength")

# A real line has about a thousand characters.
LONGEST_LINE = 100_000

# Two games further apart than this are not one series.
SAME_SERIES = timedelta(hours=12)


class OracleCsv:
    name = "oracle"

    def __init__(self, path, best_of=3):
        """best_of = how long the series are when no fixture list says so. The site admin picks it."""
        self.path = path
        self.best_of = best_of

    def labels(self):
        """{label: number of games} for everything in the file."""
        return self._read(wanted=())[0]

    def fetch(self, competition, labels, games=True):
        counts, rows = self._read(set(labels))
        batch = base.Batch(labels=counts)
        by_game = {}
        for row in rows:
            by_game.setdefault(row["gameid"], []).append(row)
        found = [_game_from(game_id, game_rows) for game_id, game_rows in by_game.items()]
        batch.series = self._series_of(found)
        if games:
            batch.games = [game for game, _ in found]
        return batch

    def _read(self, wanted):
        """Returns ({label: games}, the rows of the wanted labels)."""
        games, rows = {}, []
        try:
            with open(self.path, newline="", encoding="utf-8-sig") as f:
                reader = csv.DictReader(_lines(f))
                missing = [name for name in NEEDED if name not in (reader.fieldnames or [])]
                if missing:
                    raise base.SourceError("This is not an Oracle's Elixir match file. "
                                           f"It has no column called {', '.join(missing)}.")
                for row in reader:
                    if any(row[name] is None for name in NEEDED):
                        continue                         # the file was cut off in this line
                    label = f"{row['league']}|{row['year']}|{row['split']}"
                    games.setdefault(label, set()).add(row["gameid"])
                    if label in wanted and row["gameid"]:
                        rows.append({name: (row.get(name) or "").strip() for name in KEPT} | {"label": label})
        except (UnicodeDecodeError, csv.Error) as error:
            raise base.SourceError(f"The file cannot be read as CSV: {error}")
        return {label: len(ids) for label, ids in games.items()}, rows

    def _series_of(self, found):
        """Group the games into series and tell each game which one it belongs to."""
        series_list, latest = [], {}                     # latest: pair of teams -> (series, its games)
        for game, starts_at in sorted(found, key=lambda pair: (pair[1] or "", pair[0].game_no or 0)):
            if len(game.teams) != 2 or starts_at is None:
                continue                                 # ingest reports a game without a series
            pair = frozenset(line.team for line in game.teams)
            current = latest.get(pair)
            if current is None or not _follows(current[1][-1], game, starts_at):
                series = base.Series(key=game.key, label=game.label,
                                     team_a=game.teams[0].team, team_b=game.teams[1].team,
                                     starts_at=starts_at, best_of=self.best_of, from_games=True)
                current = latest[pair] = (series, [])
                series_list.append(current)
            game.series_key = current[0].key
            current[1].append((game, starts_at))
        for series, games in series_list:
            _set_result(series, [game for game, _ in games])
        return [series for series, _ in series_list]


def _lines(f):
    """One line after the other. A broken file can be a single line of many megabytes, and that must not fill the memory."""
    while line := f.readline(LONGEST_LINE + 1):
        if len(line) > LONGEST_LINE:
            raise base.SourceError("This is not an Oracle's Elixir match file. It has a line that is far too long.")
        yield line


def _follows(previous, game, starts_at):
    """Is this the next game of the same series?"""
    before, before_at = previous
    gap = datetime.fromisoformat(starts_at[:19]) - datetime.fromisoformat(before_at[:19])
    return (game.game_no or 0) > (before.game_no or 0) and gap <= SAME_SERIES


def _set_result(series, games):
    """Count the wins. The series is only called finished if no game number is missing."""
    for game in games:
        for line in game.teams:
            if line.win == 1 and line.team == series.team_a:
                series.wins_a += 1
            elif line.win == 1:
                series.wins_b += 1
    most = max(series.wins_a, series.wins_b)
    if most > series.best_of // 2 + 1:                   # three wins: it was a best of 5
        series.best_of = 2 * most - 1
    all_there = [game.game_no for game in games] == list(range(1, len(games) + 1))
    series.state = "finished" if all_there and most >= series.best_of // 2 + 1 else "live"


def _game_from(game_id, rows):
    """(Game, when it started)."""
    first = rows[0]
    seconds = base.whole_number(first["gamelength"])
    game = base.Game(key=game_id, series_key=game_id, label=first["label"],
                     game_no=base.whole_number(first["game"]),
                     minutes=round(seconds / 60, 2) if seconds else None)
    for row in rows:
        result = base.whole_number(row["result"])
        win = result if result in (0, 1) else None
        if row["position"].lower() == "team":
            game.teams.append(base.TeamLine(row["teamname"], win,
                                            base.whole_number(row["barons"]), base.whole_number(row["dragons"])))
        elif row["playername"]:
            game.players.append(base.PlayerLine(
                player=row["playerid"] or row["playername"], name=row["playername"], team=row["teamname"],
                role=base.role(row["position"]), champion=row["champion"],
                kills=base.whole_number(row["kills"]), deaths=base.whole_number(row["deaths"]),
                assists=base.whole_number(row["assists"]), cs=base.whole_number(row["total cs"]),
                win=win))
    return game, base.moment(first["date"])
