"""Bringing pro matches and statistics into the database.

    ingest.run(competition_id, Leaguepedia())        # fixtures, results, line-ups and statistics
    ingest.schedule(competition_id, Lolesports())    # the same without statistics
    ingest.upload(OracleCsv(path))                   # a file, for whichever competitions it holds

The source is asked first, then everything is stored in one go: if storing breaks half way,
nothing is kept. Days that changed are put in scores_due, to be scored by
scoring.score_waiting_days().

What an import never does:
  * guess who a name or a label is. Unknown ones are listed for the site admin, and the games
    that need them wait;
  * turn a blank statistic into 0, or blank out a number it already has;
  * undo what a person typed (set_by_admin on the pool, corrected on statistics, and the table corrections
    for who really played and who really won);
  * count the same game twice;
  * run while a league is drafting from the competition: nobody's player may change teams under the draft.

One source is in charge of each competition (competition_sources.is_main). It may change what is
stored. The others only add what is missing, so two sources cannot keep changing each other.
"""

import json
from collections import Counter
from dataclasses import replace
from datetime import date, datetime, timedelta

import clock
from database import connection as db
from database import corrections, pro, site
from services import scoring
from services.rosters import match_date

SERIES_PLAN = ("team_a_id", "team_b_id", "best_of", "starts_at", "match_date", "stage")
PLAYER_COLUMNS = ("player_id", "pro_team_id", "champion", "kills", "deaths", "assists", "cs", "win", "corrected")
TEAM_COLUMNS = ("pro_team_id", "win", "deaths", "barons", "dragons", "corrected")

# A played match whose day was wrong at the source is looked for this many days around.
A_FEW_DAYS = 7

# A draft in which nobody has done anything for this long doesn't hold up the results of the other leagues.
DRAFT_IS_ASLEEP = timedelta(hours=12)


class IngestError(Exception):
    """str(error) is a sentence for the site admin."""


def _now():
    return clock.now_utc().strftime("%Y-%m-%dT%H:%M:%SZ")


def drafting(competition_id):
    """Names of the leagues that are drafting from this competition right now."""
    since = clock.now_utc() - DRAFT_IS_ASLEEP
    return site.leagues_drafting(competition_id, int(since.timestamp() * 1000))


# ── The three ways in ────────────────────────────────────────────────────────

def run(competition_id, source):
    """Fetch one competition from one source and store what is new or changed. Returns a report."""
    return _import(competition_id, source, games=True)


def schedule(competition_id, source):
    """Fixtures, results and line-ups without statistics. Fewer questions to the source."""
    return _import(competition_id, source, games=False)


def upload(source):
    """A file can hold several competitions. Import each one that the admin has mapped.

    New labels in the file are remembered, so that they can be mapped and the file sent again.
    """
    found = source.labels()
    now = _now()
    with db.transaction():
        for label, games in found.items():
            pro.note_label(source.name, label, games, now)
    rows = [pro.label(source.name, label) for label in found]
    wanted = sorted({row["competition_id"] for row in rows if row["competition_id"]})

    reports = []
    for competition_id in wanted:
        try:
            reports.append(run(competition_id, source))
            site.save_setting(f"updated:{competition_id}", _now())       # the "updated" time on the pages counts files too
        except Exception as error:                       # one broken competition must not stop the others
            reports.append({"competition_id": competition_id, "source": source.name,
                            "problems": [f"Nothing was stored: {error}"]})
    return reports


def _import(competition_id, source, games):
    competition = pro.competition(competition_id)
    if competition is None:
        raise IngestError("There is no such competition.")
    labels = pro.labels_of(competition_id, source.name)
    batch = source.fetch(dict(competition), labels, games=games)     # may be slow: no transaction is open yet

    with db.transaction():
        if drafting(competition_id):                     # asked in here, so that no draft can begin meanwhile
            raise IngestError("A league is drafting from this competition. Import it again when the draft is over.")
        if pro.labels_of(competition_id, source.name) != labels:
            # The fixture list in hand is not the whole one any more. Storing it could cancel matches.
            raise IngestError("The labels were changed while the source was read. Run the import again.")
        importer = _Import(competition, source.name, _now())
        importer.store(batch, set(labels))
        kind = "results" if games else "schedule"
        pro.save_setting(f"ingest:{competition_id}:{source.name}:{kind}", importer.left_out())
    return importer.report


# ── One import ───────────────────────────────────────────────────────────────

class _Import:
    def __init__(self, competition, source, now):
        self.competition_id = competition["id"]
        self.time_zone = competition["time_zone"]
        self.source = source
        main = pro.main_source(self.competition_id)
        self.in_charge = main is None or main == source
        self.now = now
        self.days = set()                                # match days to score again
        self._read_corrections()
        self.team_ids = {}                               # the source's spelling -> our id, or None
        self.player_ids = {}                             # the source's id for a player -> our id, or None
        self.report = {"competition_id": self.competition_id, "source": source,
                       "new_series": 0, "changed_series": 0, "new_games": 0, "changed_games": 0, "pool_changes": 0,
                       "unknown_labels": [], "unknown_teams": [], "unknown_players": [], "problems": [], "days": []}

    def _read_corrections(self):
        """What was put right by hand. The source may go on saying something else."""
        self.winners = {}                                # game id -> the team that really won
        self.really_played = {}                          # game id -> [(player of the source, who really played)]
        for row in reversed(corrections.alive(self.competition_id)):     # the oldest first
            if row["winner_id"]:
                self.winners[row["game_id"]] = row["winner_id"]
            elif row["game_id"] and row["player_id"] != row["now_player_id"]:
                self.really_played.setdefault(row["game_id"], []).append((row["player_id"], row["now_player_id"]))
        self.counted_series = {pro.game(game_id)["series_id"] for game_id in self.winners}

    def problem(self, sentence):
        if sentence not in self.report["problems"]:
            self.report["problems"].append(sentence)

    def left_out(self):
        """What a person has to look at. Kept in the database until the next import."""
        return json.dumps({"competition_id": self.competition_id, "source": self.source,
                           "teams": self.report["unknown_teams"], "players": self.report["unknown_players"],
                           "problems": self.report["problems"]}, sort_keys=True)

    def store(self, batch, labels):
        for note in batch.notes:
            self.problem(note)
        self._store_labels(batch.labels)
        # label None = the source has no labels and was only asked about this competition.
        series = [item for item in batch.series if item.label is None or item.label in labels]
        games = [item for item in batch.games if item.label is None or item.label in labels]
        pool = [item for item in batch.pool if item.label is None or item.label in labels]

        self._look_up_names(series, games, pool, batch.groups)
        self._store_competition_teams(batch.groups)
        series_ids = self._store_series(series, games, batch.complete_schedule)
        newest = self._store_games(games, series_ids)
        for series_id in self.counted_series:            # a missing game can have come in now
            if count_the_result(series_id):
                self.days.add(pro.series(series_id)["match_date"])
        self._store_pool(newest, pool)

        for row in pro.teams_out_but_playing(self.competition_id):
            self.problem(f"{row['name']} is marked as knocked out but still has a match to play.")
        for day in sorted(self.days):
            scoring.queue_day(self.competition_id, day, self.now)
        self.report["days"] = sorted(self.days)

    def _store_labels(self, found):
        for label, games in sorted(found.items()):
            pro.note_label(self.source, label, games, self.now)
            if pro.label(self.source, label)["competition_id"] is None:
                self.report["unknown_labels"].append(label)

    # ── Names ────────────────────────────────────────────────────────────────

    def _look_up_names(self, series, games, pool, groups):
        teams = set(groups)
        teams |= {name for item in series for name in (item.team_a, item.team_b)}
        teams |= {line.team for game in games for line in game.teams + game.players}
        teams |= {entry.team for entry in pool}
        self.team_ids = {name: pro.team_id(self.source, name) for name in teams if name}

        players = {}                                     # the source's id -> what the admin needs to see
        for game in games:
            for line in game.players:
                players.setdefault(line.player, {"key": line.player, "name": line.name,
                                                 "team": line.team, "role": line.role})
        for entry in pool:
            players.setdefault(entry.player, {"key": entry.player, "name": entry.name,
                                              "team": entry.team, "role": entry.role})
        self.player_ids = {key: pro.player_id(self.source, key) for key in players}

        self.report["unknown_teams"] = sorted(name for name, number in self.team_ids.items() if number is None)
        self.report["unknown_players"] = [players[key] for key in sorted(players) if self.player_ids[key] is None]

    def _store_competition_teams(self, groups):
        for number in sorted({number for number in self.team_ids.values() if number}):
            pro.add_competition_team(self.competition_id, number)
        for name, group in sorted(groups.items()):
            if self.team_ids.get(name):
                pro.set_group(self.competition_id, self.team_ids[name], group)

    # ── Series ───────────────────────────────────────────────────────────────

    def _as_row(self, series):
        """What the source says about a series, under the names of our columns."""
        return {"key": series.key, "from_games": series.from_games, "lolesports_id": series.lolesports_id,
                "team_a_id": self.team_ids.get(series.team_a), "team_b_id": self.team_ids.get(series.team_b),
                "starts_at": series.starts_at,
                "match_date": match_date(series.starts_at, self.time_zone) if series.starts_at else None,
                "best_of": series.best_of, "state": series.state, "stage": series.stage,
                "wins_a": series.wins_a, "wins_b": series.wins_b}

    def _store_series(self, series, games, complete_schedule):
        """Returns {the source's key for a match: our series id}."""
        found, waiting = [], False
        for item in series:
            unknown = [name for name in (item.team_a, item.team_b) if name and not self.team_ids[name]]
            if unknown:
                waiting = True                           # listed under unknown names
            else:
                found.append(self._as_row(item))
        found.sort(key=lambda row: (row["starts_at"] or "", row["key"]))

        stored_id_of = {}                                # match key -> series that already holds its games
        for game in games:
            stored = pro.game_from_source(self.source, game.key)
            if stored:
                stored_id_of[game.series_key] = stored["series_id"]

        stored_rows = [dict(row) for row in pro.series_rows(self.competition_id)]
        matches, unclaimed = _match_series(found, stored_rows, stored_id_of, complete_schedule)

        series_ids = {}
        for new in found:
            try:
                with db.transaction():                   # one bad match does not stop the others
                    number = self._store_one_series(new, matches.get(new["key"]))
            except Exception as error:
                self.problem(f"A match on {new['match_date']} could not be stored: {error}")
                continue
            if number:
                series_ids[new["key"]] = number

        # Only the source in charge, with the whole fixture list in hand, may say a match is gone.
        if complete_schedule and self.in_charge and not waiting:
            self._cancel_dropped(found, unclaimed)
        return series_ids

    def _store_one_series(self, new, old):
        if old is None:
            if new["match_date"] is None or new["state"] == "cancelled":
                return None
            number = pro.add_series(self.competition_id, {**new, "best_of": new["best_of"] or 3})
            self.report["new_series"] += 1
            return number

        row = _merged(old, new, self.in_charge)
        if old["id"] in self.counted_series:
            row = _counted(row)
        if row["state"] == "cancelled" and old["games"]:
            self.problem(f"The match on {row['match_date']} is cancelled but has statistics. They do not count.")
        if row != old:
            pro.save_series(row)
            self.report["changed_series"] += 1
            if old["games"]:                             # points depend on the result and the day
                self.days |= {old["match_date"], row["match_date"]}
        return old["id"]

    def _cancel_dropped(self, found, unclaimed):
        """A match still to be played that left the fixture list is cancelled. It comes back if listed again."""
        days = [row["match_date"] for row in found if row["match_date"]]
        for old in unclaimed:
            if days and old["state"] == "scheduled" and not old["games"] and old["match_date"] >= min(days):
                pro.save_series({**old, "state": "cancelled"})
                self.report["changed_series"] += 1
                self.problem(f"A match on {old['match_date']} is no longer on the fixture list. Marked cancelled.")

    # ── Games ────────────────────────────────────────────────────────────────

    def _store_games(self, games, series_ids):
        """Returns {player id: (match day, team id, role, may it change him)} from each player's newest game."""
        newest = {}
        self._free_reused_keys(games, series_ids)
        all_keys = {game.key for game in games}
        for game in sorted(games, key=lambda item: item.key):
            try:
                with db.transaction():                   # one bad game does not stop the others
                    stored = self._store_game(game, series_ids, all_keys)
            except Exception as error:
                self.problem(f"Game {game.key} could not be stored: {error}")
                continue
            if stored is None:
                continue
            day, players, may_change = stored
            for line in game.players:
                number = self.player_ids[line.player]
                if number in players and line.role and (number not in newest or day >= newest[number][0]):
                    newest[number] = (day, self.team_ids[line.team], line.role, may_change)
        return newest

    def _free_reused_keys(self, games, series_ids):
        """Leaguepedia's ids are places in a list. When a match is put in front of others, or two are
        swapped, an id we stored now means another match. The stored game gives its id up, and is
        found again by its match and number."""
        for game in games:
            stored = pro.game_from_source(self.source, game.key)
            series_id = series_ids.get(game.series_key)
            if not stored or not series_id or stored["series_id"] == series_id:
                continue
            old = pro.series(stored["series_id"])
            if {self.team_ids.get(line.team) for line in game.teams} != {old["team_a_id"], old["team_b_id"]}:
                pro.take_over_game(stored["id"], self.source, f"{game.key} (was game {stored['id']})")

    def _store_game(self, game, series_ids, all_keys):
        """Returns (match day, the players stored, may this source change the game), or None if the
        game was not stored."""
        if not all(line.team for line in game.teams + game.players):
            self.problem(f"Game {game.key} has a line without a team. Not stored.")
            return None
        known = all(self.team_ids.get(line.team) for line in game.teams + game.players) \
            and all(self.player_ids[line.player] for line in game.players)
        if not known:
            return None                                  # listed under unknown names. It comes in once they are mapped

        stored = pro.game_from_source(self.source, game.key)
        series_id = series_ids.get(game.series_key) or (stored and stored["series_id"])
        if not series_id:
            self.problem(f"Game {game.key} belongs to no match on the fixture list. Not stored.")
            return None
        series = pro.series(series_id)
        teams = [self.team_ids[line.team] for line in game.teams]
        if len(teams) != 2 or set(teams) != {series["team_a_id"], series["team_b_id"]}:
            self.problem(f"Game {game.key} does not list the two teams of its match. Not stored.")
            return None
        if any(line.win is None for line in game.teams + game.players):
            self.problem(f"Game {game.key} has no winner yet. Not stored.")
            return None
        won = {self.team_ids[line.team]: line.win for line in game.teams}
        if sum(won.values()) != 1 or any(line.win != won.get(self.team_ids[line.team]) for line in game.players):
            self.problem(f"Game {game.key} does not say clearly who the winner is. Not stored.")
            return None
        if not game.game_no:
            self.problem(f"Game {game.key} has no game number. Not stored.")
            return None

        stored = stored or pro.game_number(series_id, game.game_no)
        if stored and (stored["series_id"], stored["game_no"]) != (series_id, game.game_no):
            self.problem(f"Game {game.key} moved to another match or number at the source. Left as it was.")
            return None
        if stored and stored["source"] == self.source and stored["source_game_id"] != game.key \
                and stored["source_game_id"] in all_keys:
            self.problem(f"Games {stored['source_game_id']} and {game.key} have the same number. "
                         "Only the first was stored.")
            return None

        if stored is None:
            game_id = pro.add_game(series_id, game.game_no, self.source, game.key, game.minutes)
            may_change, changed = True, True
        else:
            game_id = stored["id"]
            may_change = self.in_charge or stored["source"] == self.source
            changed = False
            if may_change and (stored["source"], stored["source_game_id"]) != (self.source, game.key):
                pro.take_over_game(game_id, self.source, game.key)     # or the source renamed it
            if game.minutes and game.minutes != stored["minutes"] and (may_change or stored["minutes"] is None):
                pro.set_minutes(game_id, game.minutes)
                changed = True

        if self.winners.get(game_id) in won:
            game = self._with_winner(game, self.winners[game_id])
        players, lines_changed = self._store_player_lines(game_id, game, may_change)
        changed = lines_changed or changed
        changed = self._store_team_lines(game_id, game, may_change) or changed
        if stored is None:
            self.report["new_games"] += 1
        elif changed:
            self.report["changed_games"] += 1
        if changed:
            self.days.add(series["match_date"])
        if len(game.players) != 10:                      # who is missing scores nothing, so somebody has to know
            self.problem(f"Game {game.key} lists {len(game.players)} players, not 10.")
        return series["match_date"], players, may_change

    def _with_winner(self, game, winner_id):
        """The game as the source has it, but won by the team that somebody said has won it."""
        def put_right(lines):
            return [replace(line, win=int(self.team_ids[line.team] == winner_id)) for line in lines]
        return replace(game, teams=put_right(game.teams), players=put_right(game.players))

    def _who_played(self, game_id, game):
        """[our player id for each line of the source]. Where somebody else really played, that is the one."""
        numbers = [self.player_ids[line.player] for line in game.players]
        for wrong, right in self.really_played.get(game_id, []):
            if right not in numbers:                     # otherwise the source has put it right by itself
                numbers = [right if number == wrong else number for number in numbers]
        return numbers

    def _store_player_lines(self, game_id, game, may_change):
        """Returns ({player id: team id} of the lines taken from the source, did anything change)."""
        stored = {row["player_id"]: _only(row, PLAYER_COLUMNS) for row in pro.player_lines(game_id)}
        listed = {}                                      # player id -> team id, as the source has it now
        in_team = Counter(row["pro_team_id"] for row in stored.values())
        changed = False
        for number, line in zip(self._who_played(game_id, game), game.players):
            team_id = self.team_ids[line.team]
            if number in listed:
                self.problem(f"Game {game.key} lists {line.name} twice. The first line was used.")
                continue
            old = stored.get(number)
            if old is None and not may_change and in_team[team_id] >= 5:
                self.problem(f"Game {game.key} lists {line.name}, but the source in charge has five others. Left out.")
                continue
            listed[number] = team_id
            new = {"player_id": number, "pro_team_id": team_id, "champion": line.champion, "kills": line.kills,
                   "deaths": line.deaths, "assists": line.assists, "cs": line.cs, "win": line.win, "corrected": 0}
            row = _updated(old, new, may_change) if old else new
            if row != old:
                pro.save_player_line(game_id, row)
                changed = True

        if may_change:
            changed = self._keep_wins_together(game_id, game, stored.values()) or changed

        # A line the source has since given to somebody else must go, or the game counts twice.
        # Only when the new list of that team is complete, so a half-loaded page removes nothing.
        # A line of a team that is not in this match goes too: its name was matched wrongly before.
        complete = {team_id for team_id, players in Counter(listed.values()).items() if players == 5}
        teams = {self.team_ids[line.team] for line in game.teams}
        for number, old in stored.items():
            gone = number not in listed and (old["pro_team_id"] in complete or old["pro_team_id"] not in teams)
            if may_change and gone and not self._kept_by_hand(game, old):
                pro.delete_player_line(game_id, number)
                changed = True
        return listed, changed

    def _keep_wins_together(self, game_id, game, stored):
        """The numbers in a corrected line stay, but who won is the same for the whole team."""
        won = {self.team_ids[line.team]: line.win for line in game.teams}
        changed = False
        for old in stored:
            win = won.get(old["pro_team_id"], old["win"])
            if old["corrected"] and win != old["win"]:
                pro.save_player_line(game_id, {**old, "win": win})
                changed = True
        return changed

    def _kept_by_hand(self, game, line):
        if line["corrected"]:
            self.problem(f"Game {game.key} has a line corrected by hand that the source no longer has. It was kept.")
        return line["corrected"]

    def _store_team_lines(self, game_id, game, may_change):
        stored = {row["pro_team_id"]: _only(row, TEAM_COLUMNS) for row in pro.team_lines(game_id)}
        changed = False
        for line in game.teams:
            team_id = self.team_ids[line.team]
            new = {"pro_team_id": team_id, "win": line.win, "deaths": pro.team_deaths(game_id, team_id),
                   "barons": line.barons, "dragons": line.dragons, "corrected": 0}
            old = stored.get(team_id)
            row = _updated(old, new, may_change) if old else new
            if row != old:
                pro.save_team_line(game_id, row)
                changed = True
        for team_id, old in stored.items():              # a team that is not in this match, see above
            gone = team_id not in [self.team_ids[line.team] for line in game.teams]
            if may_change and gone and not self._kept_by_hand(game, old):
                pro.delete_team_line(game_id, team_id)
                changed = True
        return changed

    # ── The pool ─────────────────────────────────────────────────────────────

    def _store_pool(self, newest, pool):
        """Who can be drafted, with which team and role. A game played says more than a team list."""
        for number, (day, team_id, role, may_change) in sorted(newest.items()):
            if day >= pro.latest_day(self.competition_id, number):      # an old file does not move him back
                self._set_pool(number, team_id, role, may_change)

        listed = {}
        for entry in pool:
            number, team_id = self.player_ids.get(entry.player), self.team_ids.get(entry.team)
            if not number or not team_id:
                continue
            listed.setdefault(number, {"name": entry.name, "places": []})["places"].append((team_id, entry.role))
        for number, player in sorted(listed.items()):
            if pro.latest_day(self.competition_id, number) is not None:
                continue                                 # his games already say where he plays
            if len({team_id for team_id, _ in player["places"]}) > 1:
                self.problem(f"{player['name']} is on the lists of two teams. Check which one is right.")
            self._set_pool(number, *player["places"][0], self.in_charge)

    def _set_pool(self, number, team_id, role, may_change):
        row = pro.pool_row(self.competition_id, number)
        if row and not may_change:
            return
        if row and (row["set_by_admin"] or (row["pro_team_id"], row["role"]) == (team_id, role)):
            return
        active = row["active"] if row else 1
        pro.set_pool_row(self.competition_id, number, team_id, role, active, set_by_admin=0)
        self.report["pool_changes"] += 1


# ── Which stored series is which ─────────────────────────────────────────────

def _match_series(found, stored, stored_id_of, complete_schedule):
    """Pair each match from the source with the series we already have, so none is stored twice.

    Returns ({the source's key: stored row}, stored rows that nothing claimed).
    The surest sign is tried first for all matches, then the next one for those left over.
    """
    def holds_its_games(new, old):
        if old["id"] != stored_id_of.get(new["key"]):
            return False
        # An id can come to mean another match (see _free_reused_keys). Then the stored one is still
        # on the list, under a new id.
        return _same_teams(new, old) or not any(_same_teams(other, old) and _days_apart(other, old) <= A_FEW_DAYS
                                                for other in found)

    def has_its_lolesports_id(new, old):
        return new["lolesports_id"] is not None and old["lolesports_id"] == new["lolesports_id"]

    def same_teams_same_day(new, old):
        return _same_teams(new, old) and old["match_date"] == new["match_date"]

    def same_teams_about_the_same_time(new, old):        # either side of midnight
        if not _same_teams(new, old) or not new["starts_at"] or not old["starts_at"]:
            return False
        gap = datetime.fromisoformat(new["starts_at"][:19]) - datetime.fromisoformat(old["starts_at"][:19])
        return abs(gap) <= timedelta(hours=12)

    def moved_to_another_day(new, old):
        return complete_schedule and _same_teams(new, old) and not old["games"] and old["state"] != "finished"

    def day_was_put_right(new, old):                     # a played match whose date was wrong
        return complete_schedule and _same_teams(new, old) and new["state"] in ("live", "finished") \
            and _days_apart(new, old) <= A_FEW_DAYS

    def one_team_was_put_right(new, old):                # nobody plays two matches at the same moment
        shared = {new["team_a_id"], new["team_b_id"]} & {old["team_a_id"], old["team_b_id"]} - {None}
        return bool(shared) and new["starts_at"] is not None and new["starts_at"] == old["starts_at"]

    def teams_were_not_known(new, old):
        teams_new = {new["team_a_id"], new["team_b_id"]}
        teams_old = {old["team_a_id"], old["team_b_id"]}
        if None not in teams_new | teams_old or new["starts_at"] is None or new["starts_at"] != old["starts_at"]:
            return False
        return teams_new - {None} <= teams_old or teams_old - {None} <= teams_new

    free = {old["id"]: old for old in stored}
    matches = {}
    for is_same in (holds_its_games, has_its_lolesports_id, same_teams_same_day, same_teams_about_the_same_time,
                    moved_to_another_day, day_was_put_right, one_team_was_put_right, teams_were_not_known):
        for new in found:
            candidates = [old for old in free.values() if new["key"] not in matches and is_same(new, old)]
            if candidates:
                closest = min(candidates, key=lambda old: (_days_apart(new, old), old["starts_at"] != new["starts_at"],
                                                           old["id"]))
                matches[new["key"]] = free.pop(closest["id"])
    return matches, list(free.values())


def _same_teams(new, old):
    teams = {new["team_a_id"], new["team_b_id"]}
    return None not in teams and teams == {old["team_a_id"], old["team_b_id"]}


def _days_apart(new, old):
    if new["match_date"] is None:
        return 0
    return abs((date.fromisoformat(new["match_date"]) - date.fromisoformat(old["match_date"])).days)


# ── A series in which a winner was put right by hand ─────────────────────────

def count_the_result(series_id):
    """Its result follows its games. Returns whether that changed anything."""
    old = dict(pro.series(series_id))
    new = _counted(old)
    if new != old:
        pro.save_series(new)
    return new != old


def _counted(series):
    """The result, counted from the games. Only if all of them are here: the result says how many were played."""
    won = pro.games_won(series["id"])
    if sum(won.values()) != series["wins_a"] + series["wins_b"]:
        return series
    return {**series, "wins_a": won.get(series["team_a_id"], 0), "wins_b": won.get(series["team_b_id"], 0)}


# ── What may change ──────────────────────────────────────────────────────────

def _merged(old, new, in_charge):
    """The stored series with what the source says now. A blank never replaces something known."""
    row = dict(old)
    a_is_b = new["team_a_id"] is not None and new["team_a_id"] == old["team_b_id"]
    b_is_a = new["team_b_id"] is not None and new["team_b_id"] == old["team_a_id"]
    if a_is_b or b_is_a:                                 # the source lists the two teams the other way round
        new = {**new, "team_a_id": new["team_b_id"], "team_b_id": new["team_a_id"],
               "wins_a": new["wins_b"], "wins_b": new["wins_a"]}

    if not new["from_games"]:                            # statistics say nothing about the plan
        for column in SERIES_PLAN:
            if new[column] not in (None, "") and (in_charge or row[column] in (None, "")):
                row[column] = new[column]
    if new["lolesports_id"] and not row["lolesports_id"]:
        row["lolesports_id"] = new["lolesports_id"]
    if _takes_result(old, new, in_charge):
        for column in ("state", "wins_a", "wins_b"):
            row[column] = new[column]
        if new["from_games"] and max(row["wins_a"], row["wins_b"]) > row["best_of"] // 2 + 1:
            row["best_of"] = new["best_of"]              # three wins cannot be a best of 3
    return row


def _takes_result(old, new, in_charge):
    if old["state"] == "finished":                       # a result is only corrected, never taken back
        return in_charge and new["state"] in ("finished", "cancelled")
    if in_charge and not new["from_games"]:
        return True
    # Anything else only moves a series forward.
    more_games = new["wins_a"] + new["wins_b"] >= old["wins_a"] + old["wins_b"]
    return new["state"] in ("live", "finished") and more_games


def _updated(old, new, may_change):
    """A stored line of statistics with the new numbers. Blank never replaces a number, and a line
    that somebody corrected by hand stays."""
    if old["corrected"]:
        return old
    row = dict(old)
    for column, value in new.items():
        if column != "corrected" and value not in (None, "") and (may_change or old[column] in (None, "")):
            row[column] = value
    return row


def _only(row, columns):
    return {column: row[column] for column in columns}
