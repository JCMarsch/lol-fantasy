"""What every source of pro data hands back.

There are three sources: leaguepedia.py (the main one), oracle_csv.py (a file the site admin
uploads) and lolesports.py (the official fixture list). Each one is an object with

    name                                    'leaguepedia', 'oracle' or 'lolesports'
    fetch(competition, labels, games=True)  returns a Batch

`competition` is the row from the competitions table. `labels` are this source's own names for
it, such as 'LCK/2027 Season/Cup', as the site admin mapped them. A source only reads. It never
touches the database: services/ingest.py does that.

Teams and players are written the way the source writes them. ingest looks them up in
pro_team_names and player_names and never guesses.

None means "the source left it blank". It is never turned into 0.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone

# Every way the sources write a role. Anything else (a coach, say) is not a role.
ROLES = {"top": "Top", "jungle": "Jungle", "jng": "Jungle", "mid": "Mid",
         "bot": "ADC", "adc": "ADC", "support": "Support", "sup": "Support"}


class SourceError(Exception):
    """The source could not be read. str(error) is a sentence for the site admin."""


@dataclass
class Series:
    """A best of 1, 3 or 5: played, being played or still to come."""
    key: str                     # the source's id for this match. Games point at it
    label: str | None            # the source's name for the competition. None = only this one was asked for
    team_a: str | None           # None = not known yet, as in a later playoff round
    team_b: str | None
    starts_at: str | None        # UTC, '2027-01-14T08:00:00Z'
    best_of: int | None
    wins_a: int = 0
    wins_b: int = 0
    state: str = "scheduled"     # scheduled, live, finished, cancelled
    stage: str = ""
    lolesports_id: str | None = None
    from_games: bool = False     # True = worked out from the statistics, because the source has no fixture list


@dataclass
class TeamLine:
    """One pro team in one game. Its deaths are added up from the players."""
    team: str
    win: int | None
    barons: int | None
    dragons: int | None


@dataclass
class PlayerLine:
    """One player in one game."""
    player: str                  # the source's own id for him, the thing that is looked up
    name: str                    # what people see
    team: str
    role: str | None
    champion: str
    kills: int | None
    deaths: int | None
    assists: int | None
    cs: int | None
    win: int | None


@dataclass
class Game:
    """One map."""
    key: str                     # the source's id for this game
    series_key: str
    label: str | None
    game_no: int | None
    minutes: float | None
    teams: list = field(default_factory=list)       # TeamLine
    players: list = field(default_factory=list)     # PlayerLine


@dataclass
class PoolPlayer:
    """A player on a team's list for the competition, whether or not he has played yet."""
    label: str | None
    team: str
    player: str
    name: str
    role: str


@dataclass
class Batch:
    """Everything one fetch brought back."""
    series: list = field(default_factory=list)      # Series
    games: list = field(default_factory=list)       # Game
    pool: list = field(default_factory=list)        # PoolPlayer
    groups: dict = field(default_factory=dict)      # {team: group name}
    labels: dict = field(default_factory=dict)      # {label: games seen}, also labels nobody asked for
    complete_schedule: bool = False                 # True = `series` is the whole fixture list
    notes: list = field(default_factory=list)       # sentences for the site admin


# ── Reading what a source wrote ──────────────────────────────────────────────

def whole_number(text):
    """'7' or '7.0' -> 7. Blank, unreadable or below zero -> None, never 0."""
    text = str(text).strip().removesuffix(".0")
    return int(text) if text.isdecimal() and len(text) < 10 else None      # longer is no statistic


def role(text):
    """'Bot' -> 'ADC'. None if it is not one of the five roles."""
    for part in str(text or "").split(","):
        if part.strip().lower() in ROLES:
            return ROLES[part.strip().lower()]
    return None


def moment(text):
    """A UTC time, '2027-01-14 08:00:00' or '2027-01-14T08:00:00Z', in the app's own shape.
    None if blank or unreadable."""
    text = str(text or "").strip()
    if len(text) < 16:                   # a date without a time is not a moment
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if not 2000 <= parsed.year <= 2100:  # a typing mistake, and the edges of the calendar cannot be converted
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
