"""Leaguepedia, the main source of pro data. It works without a login.

It is a free community wiki, so this file is deliberately slow and polite: it says what it is,
waits between requests, and waits much longer when told to. If Leaguepedia refuses or answers
with something that is not data (a bot check, say), we stop. Upload a CSV instead.

The content is CC BY-SA: every page that shows it has to show CREDIT.

A "label" here is a tournament page, such as 'LCK/2027 Season/Cup'. One competition can have
several, for example the regular rounds and the play-offs that follow them.
"""

import re
import time

import requests

from integrations import base

API_URL = "https://lol.fandom.com/api.php"
CREDIT = "Match data from Leaguepedia (lol.fandom.com), CC BY-SA 3.0."
USER_AGENT = "fantasy-league-importer/1.0"

PAUSE_SECONDS = 3                        # before every request
BACK_OFF_SECONDS = (15, 60, 180)         # when told to slow down, then we give up
LONGEST_WAIT = 600                       # told to stay away for longer than this: give up at once
PAGE_SIZE = 500                          # the most one request may return
MOST_PAGES = 40                          # a stop, in case something goes round in circles
TRY_LATER = ("ratelimited", "maxlag", "readonly")


# ── Asking ───────────────────────────────────────────────────────────────────

def _ask(params):
    """One request. Returns the rows, or raises SourceError."""
    for back_off in (*BACK_OFF_SECONDS, None):
        time.sleep(PAUSE_SECONDS)
        try:
            response = requests.get(API_URL, params=params, headers={"User-Agent": USER_AGENT}, timeout=30)
        except requests.RequestException as error:
            raise base.SourceError(f"Leaguepedia could not be reached: {error}")
        data = _json(response)
        error = (data or {}).get("error")

        if response.status_code in (429, 503) or (error and error.get("code") in TRY_LATER):
            asked_for = base.whole_number(response.headers.get("Retry-After")) or 0
            if back_off is None or asked_for > LONGEST_WAIT:
                break
            time.sleep(max(back_off, asked_for))
            continue
        if error:
            raise base.SourceError(f"Leaguepedia refused the question: {error.get('info') or error.get('code')}")
        if response.status_code != 200 or data is None or "cargoquery" not in data:
            raise base.SourceError(f"Leaguepedia sent no data (status {response.status_code}). "
                                   "Try again later, or upload a CSV.")
        return [row["title"] for row in data["cargoquery"]]
    raise base.SourceError("Leaguepedia asked us to slow down. Try again later.")


def _json(response):
    try:
        data = response.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _rows(table, fields, where, order_by):
    """All rows of one question, page by page."""
    params = {"action": "cargoquery", "format": "json", "maxlag": 5, "limit": PAGE_SIZE,
              "tables": table,
              "fields": ",".join(f"{table}.{name}" for name in fields),
              "where": where,
              "order_by": ",".join(f"{table}.{name}" for name in order_by)}
    rows = []
    for page in range(MOST_PAGES):
        got = _ask({**params, "offset": page * PAGE_SIZE})
        rows += got
        if len(got) < PAGE_SIZE:
            return rows
    raise base.SourceError(f"Leaguepedia has more than {MOST_PAGES * PAGE_SIZE} rows in {table}. That cannot be right.")


def _quoted(text):
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _on_pages(table, labels):
    return "(" + " OR ".join(f"{table}.OverviewPage={_quoted(label)}" for label in labels) + ")"


def pages(season):
    """The tournament pages of one season, such as 'LCK/2027 Season'. For the site admin to map."""
    rows = _rows("Tournaments", ["OverviewPage"], f"Tournaments.OverviewPage LIKE {_quoted(season + '/%')}",
                 ["OverviewPage"])
    return [row["OverviewPage"] for row in rows]


# ── The source ───────────────────────────────────────────────────────────────

class Leaguepedia:
    name = "leaguepedia"

    def fetch(self, competition, labels, games=True):
        """Fixtures, results, line-ups and groups. With games=True the statistics too."""
        batch = base.Batch(complete_schedule=True)
        if not labels:
            batch.notes.append("No Leaguepedia page is mapped to this competition yet.")
            return batch
        self._series(labels, batch)
        if games:
            self._games(labels, batch)
        self._pool(labels, batch)
        self._groups(labels, batch)
        self._labels(labels, batch)
        return batch

    def _series(self, labels, batch):
        rows = _rows("MatchSchedule",
                     ["MatchId", "OverviewPage", "Team1", "Team2", "DateTime_UTC", "BestOf", "Winner",
                      "Team1Score", "Team2Score", "Phase", "FF", "IsNullified"],
                     _on_pages("MatchSchedule", labels), ["MatchId"])
        for row in rows:
            batch.series.append(_series_from(row))

    def _games(self, labels, batch):
        games = {}
        for row in _rows("ScoreboardGames",
                         ["GameId", "MatchId", "OverviewPage", "N_GameInMatch", "Team1", "Team2", "WinTeam",
                          "Gamelength_Number", "Team1Barons", "Team2Barons", "Team1Dragons", "Team2Dragons"],
                         _on_pages("ScoreboardGames", labels), ["GameId"]):
            games[row["GameId"]] = _game_from(row)
        for row in _rows("ScoreboardPlayers",
                         ["GameId", "Link", "Team", "IngameRole", "Champion", "Kills", "Deaths", "Assists",
                          "CS", "PlayerWin"],
                         _on_pages("ScoreboardPlayers", labels), ["GameId", "Link"]):
            game = games.get(row["GameId"])
            if game and row.get("Link"):
                game.players.append(_player_from(row))
        batch.games = list(games.values())

    def _pool(self, labels, batch):
        rows = _rows("TournamentPlayers", ["OverviewPage", "Team", "Player", "Role"],
                     _on_pages("TournamentPlayers", labels), ["Team", "Player", "OverviewPage"])
        for row in rows:
            role = base.role(row.get("Role"))            # coaches have no role of the five
            if role and row.get("Player") and row.get("Team"):
                batch.pool.append(base.PoolPlayer(row["OverviewPage"], row["Team"], row["Player"],
                                                  display_name(row["Player"]), role))

    def _groups(self, labels, batch):
        rows = _rows("TournamentGroups", ["OverviewPage", "Team", "GroupName"],
                     _on_pages("TournamentGroups", labels), ["Team", "OverviewPage"])
        for row in rows:
            if row.get("Team") and row.get("GroupName"):
                batch.groups[row["Team"]] = row["GroupName"]

    def _labels(self, labels, batch):
        """Other pages of the same season (new play-offs, say) are listed for the site admin."""
        seasons = sorted({label.rsplit("/", 1)[0] for label in labels if "/" in label})
        for page in labels:
            batch.labels[page] = len([game for game in batch.games if game.label == page])
        for season in seasons:
            for page in pages(season):
                batch.labels.setdefault(page, 0)


def display_name(link):
    """A wiki page name without its bracket: 'Loki (Lee Sang-min)' -> 'Loki'."""
    return re.sub(r"\s*\([^()]*\)\s*$", "", link)


def _team(text):
    text = (text or "").strip()
    return None if text in ("", "TBD") else text


def _series_from(row):
    wins_a = base.whole_number(row.get("Team1Score")) or 0
    wins_b = base.whole_number(row.get("Team2Score")) or 0
    best_of = base.whole_number(row.get("BestOf"))
    if row.get("IsNullified") == "1":
        state = "cancelled"
    elif row.get("Winner") in ("1", "2") or (best_of == 2 and wins_a + wins_b == 2):
        state = "finished"
    elif wins_a + wins_b:
        state = "live"
    else:
        state = "scheduled"
    return base.Series(
        key=row["MatchId"], label=row["OverviewPage"],
        team_a=_team(row.get("Team1")), team_b=_team(row.get("Team2")),
        starts_at=base.moment(row.get("DateTime UTC")), best_of=best_of,
        wins_a=wins_a, wins_b=wins_b, state=state,
        stage=row.get("Phase") or row["OverviewPage"].rsplit("/", 1)[-1])


def _game_from(row):
    minutes = None
    try:
        minutes = round(float(row.get("Gamelength Number") or ""), 2)
    except ValueError:
        pass
    if minutes is not None and not 0 < minutes < 1000:   # 'nan' and 'inf' are numbers to Python
        minutes = None
    game = base.Game(key=row["GameId"], series_key=row["MatchId"], label=row["OverviewPage"],
                     game_no=base.whole_number(row.get("N GameInMatch")), minutes=minutes)
    sides = [_team(row.get("Team1")), _team(row.get("Team2"))]
    winner = _team(row.get("WinTeam"))
    if winner not in sides:                              # another spelling: that does not make two losers
        winner = None
    for side, team in zip(("1", "2"), sides):
        if team:
            game.teams.append(base.TeamLine(
                team, int(team == winner) if winner else None,
                base.whole_number(row.get(f"Team{side}Barons")),
                base.whole_number(row.get(f"Team{side}Dragons"))))
    return game


def _player_from(row):
    return base.PlayerLine(
        player=row["Link"], name=display_name(row["Link"]), team=row.get("Team") or "",
        role=base.role(row.get("IngameRole")), champion=row.get("Champion") or "",
        kills=base.whole_number(row.get("Kills")), deaths=base.whole_number(row.get("Deaths")),
        assists=base.whole_number(row.get("Assists")), cs=base.whole_number(row.get("CS")),
        win={"Yes": 1, "No": 0}.get(row.get("PlayerWin")))
