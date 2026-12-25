"""An invented pro season, written down as the real sources write it.

    season = ProSeason("2027-06-02", weeks=8, seed=7)
    season.wiki(tables, now)            what Leaguepedia shows at that moment
    season.oracle_file(path, now)       the file of Oracle's Elixir as it is at that moment
    season.points("Faker", "2027-06-03")     our own sum with the usual rules

This file knows nothing of the app: no database, no services. So the points it works out are a second opinion.
Names of teams and players are real, every match and every number is made up.
"""

import csv
import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

ROLES = ["Top", "Jungle", "Mid", "ADC", "Support"]
LINE_UPS = {
    "T1": "Zeus Oner Faker Peyz Keria", "Gen.G": "Siwoo Sharvel Chovy Ruler Cloud",
    "Hanwha Life Esports": "Kiin Canyon Zeka Gumayusi Career", "Dplus KIA": "Doran Kanavi ShowMaker Smash Delight",
    "KT Rolster": "PerfecT Raptor Bdd Taeyoon Kellin", "Nongshim RedForce": "Kingen Pyosik Calix Deft Andil",
    "DN SOOPers": "DuDu Cuzz Ucal deokdam Bluffing", "BNK FEARX": "Thanatos Vincenzo VicLa Noah Quantum",
    "Kiwoom DRX": "Haetae Lucid Scout Viper Duro", "HANJIN BRION": "Casting GIDEON Roamer Teddy Namgung"}
PAGE = "LCK/2027 Season/Rounds 1-2"                      # what Leaguepedia calls the competition
ORACLE_LABEL = "LCK|2027|Rounds 1-2"                     # and what the file calls it
IN_THE_FILE = {"BNK FEARX": "BNK FearX", "DN SOOPers": "DN Freecs"}       # one other spelling, and one other name
WITH_BRACKET = {"Cloud": "Cloud (Moon Hyeon-ho)", "Teddy": "Teddy (Park Jin-seong)"}       # there are several of these
RESULT_AFTER, STATISTICS_AFTER = timedelta(hours=2, minutes=30), timedelta(hours=4)


@dataclass
class Match:
    number: str                                          # "Week 1_1"
    starts_at: datetime
    teams: tuple
    best_of: int
    games: list = field(default_factory=list)            # who won, and the lines of both teams
    statistics_at: datetime = None                       # when the sources have them

    def wins(self, team):
        return sum(game["winner"] == team for game in self.games)

    def winner(self):
        return max(self.teams, key=self.wins)

    def day(self):
        """The day in Seoul."""
        return str(self.starts_at.astimezone(ZoneInfo("Asia/Seoul")).date())


def moment(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


class ProSeason:
    def __init__(self, first_day, weeks, seed):
        """Ten matches a week, two a day from Wednesday to Sunday. No team plays twice on one day."""
        self.random, self.matches = random.Random(seed), []
        rounds = self._rounds()
        for week in range(1, weeks + 1):
            pairs = rounds.pop(0) + rounds.pop(0)
            if len(rounds) < 2:
                rounds += self._rounds()
            for place, pair in enumerate(pairs):
                day = date.fromisoformat(first_day) + timedelta(days=7 * (week - 1) + place // 2)
                starts_at = moment(f"{day}T{8 + 2 * (place % 2):02d}:00:00Z")
                match = Match(f"Week {week}_{place + 1}", starts_at, pair, 5 if place == 9 else 3)
                match.statistics_at = starts_at + STATISTICS_AFTER
                while max(match.wins(team) for team in pair) <= match.best_of // 2:
                    match.games.append(self._game(pair))
                self.matches.append(match)

    def _rounds(self):
        """Everybody against everybody: nine rounds of five matches. One stays, the others go round the table."""
        teams, rounds = list(LINE_UPS), []
        for _ in range(9):
            rounds.append([(teams[place], teams[9 - place]) for place in range(5)])
            teams = [teams[0], teams[-1], *teams[1:-1]]
        return rounds

    def _game(self, pair):
        winner = self.random.choice(pair)
        kills = {team: self.random.randint(13, 24) if team == winner else self.random.choice([0, 3, 6, 9, 12]) for team in pair}
        game = {"winner": winner, "minutes": self.random.randint(24, 41), "teams": {}, "players": {}}
        for team, other in (pair, pair[::-1]):
            won = team == winner
            game["teams"][team] = {"barons": self.random.randint(1, 2) if won else 0, "dragons": self.random.randint(0, 4)}
            killers = self.random.choices(range(5), [20, 17, 25, 32, 6], k=kills[team])
            victims = self.random.choices(range(5), k=kills[other])
            for place, name in enumerate(LINE_UPS[team].split()):
                game["players"][name] = {
                    "team": team, "role": ROLES[place], "kills": killers.count(place), "deaths": victims.count(place),
                    "assists": sum(self.random.random() < .55 for _ in range(kills[team] - killers.count(place))),
                    "cs": self.random.randint(20, 50) if place == 4 else self.random.randint(180, 360)}
        return game

    # ── Our own sums ─────────────────────────────────────────────────────────

    def points(self, name, day):
        """Points of a player or a pro team on one day with the usual rules. None if they did not play."""
        for match in self.matches:
            if match.day() != day:
                continue
            team = name if name in LINE_UPS else next((one for one in match.teams if name in LINE_UPS[one].split()), None)
            if team not in match.teams:
                continue
            share = (match.best_of // 2 + 1) / len(match.games)          # a 2-1 pays like a 2-0
            total = 0
            for game in match.games:
                won = game["winner"] == team
                if name == team:
                    total += share * (5 * won + game["teams"][team]["barons"] + game["teams"][team]["dragons"])
                else:
                    line = game["players"][name]
                    total += share * (3 * line["kills"] - line["deaths"] + 1.5 * line["assists"] + line["cs"] / 20 + 2 * won)
            if name == team:
                deaths = [sum(line["deaths"] for line in game["players"].values() if line["team"] == team) for game in match.games]
                total += 5 if 0 in deaths else 0
                total += 3 if match.best_of == 5 and match.wins(team) == len(match.games) else 0
            return round(total, 2)
        return None

    def add_kills(self, name, day, kills):
        """The sources correct a line: this player had more kills in his first game of that day."""
        match = next(match for match in self.matches if match.day() == day and name in match.games[0]["players"])
        match.games[0]["players"][name]["kills"] += kills

    def days_until(self, now):
        """The days whose matches all have their statistics by now."""
        late = {match.day() for match in self.matches if match.statistics_at > moment(now)}
        return sorted({match.day() for match in self.matches} - late)

    def has_begun(self, day, now):
        return any(match.day() == day and match.starts_at <= moment(now) for match in self.matches)

    # ── Leaguepedia ──────────────────────────────────────────────────────────

    def wiki(self, now):
        """{table: rows}, with the columns and the texts of the real answers."""
        now = moment(now)
        page, played = {"OverviewPage": PAGE}, []
        tables = {"MatchSchedule": [], "ScoreboardGames": [], "ScoreboardPlayers": [],
                  "TournamentGroups": [], "Tournaments": [page, {"OverviewPage": "LCK/2027 Season/Cup"}]}
        for match in self.matches:
            a, b = match.teams
            row = {**page, "MatchId": f"{PAGE}_{match.number}", "Team1": a, "Team2": b, "BestOf": str(match.best_of),
                   "DateTime UTC": f"{match.starts_at:%Y-%m-%d %H:%M:%S}", "Winner": "", "Team1Score": "", "Team2Score": "",
                   "FF": "", "IsNullified": "0", "Phase": ""}
            if now >= match.starts_at + RESULT_AFTER:
                row.update(Winner="1" if match.winner() == a else "2", Team1Score=str(match.wins(a)), Team2Score=str(match.wins(b)))
            tables["MatchSchedule"].append(row)
            if now >= match.statistics_at:
                played.append(match)
        for match in played:
            for number, game in enumerate(match.games, 1):
                key = f"{PAGE}_{match.number}_{number}"
                # In this table the sides are those of the map, so they need not stand as in the fixture list.
                a, b = match.teams if number % 2 else match.teams[::-1]
                tables["ScoreboardGames"].append({
                    **page, "GameId": key, "MatchId": f"{PAGE}_{match.number}", "N GameInMatch": str(number), "Team1": a,
                    "Team2": b, "WinTeam": game["winner"], "Gamelength Number": f"{game['minutes']}.116666666667",
                    "Team1Barons": str(game["teams"][a]["barons"]), "Team2Barons": str(game["teams"][b]["barons"]),
                    "Team1Dragons": str(game["teams"][a]["dragons"]), "Team2Dragons": str(game["teams"][b]["dragons"])})
                for name, line in game["players"].items():
                    tables["ScoreboardPlayers"].append({
                        **page, "GameId": key, "Link": WITH_BRACKET.get(name, name), "Team": line["team"],
                        "IngameRole": "Bot" if line["role"] == "ADC" else line["role"], "Champion": "Ahri",
                        "Kills": str(line["kills"]), "Deaths": str(line["deaths"]), "Assists": str(line["assists"]),
                        "CS": str(line["cs"]), "PlayerWin": "Yes" if line["team"] == game["winner"] else "No"})
        tables["TournamentPlayers"] = [
            {**page, "Team": team, "Player": WITH_BRACKET.get(name, name), "Role": "Bot" if role == "ADC" else role}
            for team, names in LINE_UPS.items() for name, role in [*zip(names.split(), ROLES), (f"{team} coach", "Coach")]]
        return tables

    # ── Oracle's Elixir ──────────────────────────────────────────────────────

    def oracle_file(self, path, now):
        """One file for the whole year and all leagues: twelve lines for every game, and most columns are not for us."""
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, ORACLE_COLUMNS)
            writer.writeheader()
            for match in self.matches:
                if match.statistics_at > moment(now):
                    continue
                for number, game in enumerate(match.games, 1):
                    starts_at = match.starts_at + timedelta(minutes=50 * (number - 1) + 8)
                    key = f"LOLTMNT03_{match.number}_{number}".replace(" ", "")
                    writer.writerows(_oracle_lines(key, "LCK", "Rounds 1-2", starts_at, number, game))
                    # The same game once more under other names: a league that nobody here plays with.
                    writer.writerows(_oracle_lines("LEC" + key, "LEC", "Spring", starts_at, number, game))
        return str(path)


ORACLE_COLUMNS = (
    "gameid,datacompleteness,url,league,year,split,playoffs,date,game,patch,participantid,side,position,playername,playerid,"
    "teamname,teamid,firstPick,champion,ban1,ban2,ban3,ban4,ban5,pick1,pick2,pick3,pick4,pick5,gamelength,result,kills,deaths,"
    "assists,teamkills,teamdeaths,doublekills,triplekills,quadrakills,pentakills,firstblood,team kpm,ckpm,firstdragon,dragons,"
    "opp_dragons,elementaldrakes,heralds,void_grubs,firstbaron,barons,opp_barons,towers,inhibitors,damagetochampions,dpm,"
    "wardsplaced,visionscore,totalgold,earnedgold,total cs,minionkills,monsterkills,cspm,goldat10,xpat10,csat10").split(",")


def _oracle_lines(key, league, split, starts_at, number, game):
    lines = []
    for side, team in zip(("Blue", "Red"), game["teams"]):
        players = {name: line for name, line in game["players"].items() if line["team"] == team}
        sums = {what: sum(line[what] for line in players.values()) for what in ("kills", "deaths", "assists")}
        shared = {"gameid": key, "datacompleteness": "complete", "league": league, "year": "2027", "split": split,
                  "playoffs": "0", "date": f"{starts_at:%Y-%m-%d %H:%M:%S}", "game": number, "patch": "17.11", "side": side,
                  "teamname": IN_THE_FILE.get(team, team), "teamid": f"oe:team:{team}", "gamelength": game["minutes"] * 60,
                  "result": int(team == game["winner"]), "teamkills": sums["kills"], "teamdeaths": sums["deaths"]}
        for name, line in players.items():
            lines.append({**shared, "participantid": ROLES.index(line["role"]) + 1, "playername": name, "champion": "Ahri",
                          "position": {"Top": "top", "Jungle": "jng", "Mid": "mid", "ADC": "bot", "Support": "sup"}[line["role"]],
                          "playerid": f"oe:player:{league}{name}", "kills": line["kills"], "deaths": line["deaths"],
                          "assists": line["assists"], "total cs": line["cs"]})
        lines.append({**shared, **sums, "participantid": 100, "position": "team",
                      "barons": float(game["teams"][team]["barons"]), "dragons": float(game["teams"][team]["dragons"])})
    return lines
