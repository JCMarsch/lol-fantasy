"""Who may take whom in a draft, and who is suggested next.

Words used here:
  item  = ("player", 7) or ("team", 3), as in services/rosters.py
  seat  = one fantasy team's row in draft_teams
  list  = the ranked wish list of a manager (table draft_queue_items)
"""

import json

from database import connection as db
from services import rosters


class DraftError(Exception):
    """str(error) is a short code such as 'taken'. services/draft_text.py has a sentence for each."""


# ── Reading rows ─────────────────────────────────────────────────────────────

def get_draft(league_id, draft_id):
    draft = db.one("SELECT * FROM drafts WHERE league_id = ? AND id = ?", (league_id, draft_id))
    if draft is None:
        raise DraftError("no_such_draft")
    return draft


def get_seat(league_id, draft_id, team_id):
    seat = db.one("SELECT * FROM draft_teams WHERE league_id = ? AND draft_id = ? AND team_id = ?",
                  (league_id, draft_id, team_id))
    if seat is None:
        raise DraftError("not_in_this_draft")
    return seat


def get_seats(league_id, draft_id):
    return db.query("SELECT * FROM draft_teams WHERE league_id = ? AND draft_id = ? ORDER BY seat",
                    (league_id, draft_id))


def get_list(league_id, draft_id, team_id):
    """The manager's wish list, best first: [item, ...]"""
    rows = db.query("""SELECT player_id, pro_team_id FROM draft_queue_items
                       WHERE league_id = ? AND draft_id = ? AND team_id = ? ORDER BY position""",
                    (league_id, draft_id, team_id))
    return [item_of(row["player_id"], row["pro_team_id"]) for row in rows]


def item_of(player_id, pro_team_id):
    """The item behind the two database columns, or None if both are empty."""
    if player_id:
        return ("player", player_id)
    if pro_team_id:
        return ("team", pro_team_id)
    return None


def columns(item):
    """(player_id, pro_team_id) for the database. The one that does not apply is None."""
    if item is None:
        return None, None
    kind, number = item
    return (number, None) if kind == "player" else (None, number)


def key_of(item):
    """'player:7'. JSON cannot use a pair as a key."""
    return f"{item[0]}:{item[1]}"


def name_of(item):
    player_id, pro_team_id = columns(item)
    if player_id:
        return db.one("SELECT name FROM players WHERE id = ?", (player_id,))["name"]
    return db.one("SELECT name FROM pro_teams WHERE id = ?", (pro_team_id,))["name"]


def pool(league_id):
    """Everybody who can be drafted in this league: {item: role}"""
    found = {}
    for row in db.query("SELECT player_id, role FROM league_players WHERE league_id = ?", (league_id,)):
        found["player", row["player_id"]] = row["role"]
    for row in db.query("SELECT pro_team_id FROM league_pro_teams WHERE league_id = ?", (league_id,)):
        found["team", row["pro_team_id"]] = "Team"
    return found


# ── Can every team still fill every slot? ────────────────────────────────────

def can_finish(teams, left, slots):
    """teams = [[role, ...], ...], what each team has drafted so far.
    left  = {role: how many are still free}

    Every slot of every team needs somebody: a player the team already has, or a free one. We give
    each slot somebody in turn. If nobody is left for it, we ask the others to make do with somebody
    else. If that fails too, the draft could not be finished.
    """
    if any(rosters.fit(slots, list(enumerate(roles))) is None for roles in teams):
        return False

    # Where players can come from, and how many: ("free", "Mid") or (team number, "Mid").
    supply = {("free", role): count for role, count in left.items()}
    for number, roles in enumerate(teams):
        for role in roles:
            supply[number, role] = supply.get((number, role), 0) + 1

    places = [(number, slot["roles"]) for number in range(len(teams)) for slot in slots]
    users = {source: [] for source in supply}            # which places take somebody from this source

    def find_somebody(place, tried):
        number, roles = places[place]
        for source in [(owner, role) for role in roles for owner in (number, "free")]:
            if source in tried or not supply.get(source):
                continue
            tried.add(source)
            if len(users[source]) < supply[source]:
                users[source].append(place)
                return True
            for other in list(users[source]):
                if find_somebody(other, tried):          # the other place found somebody else
                    users[source].remove(other)
                    users[source].append(place)
                    return True
        return False

    return all(find_somebody(place, set()) for place in range(len(places)))


# ── The board at this moment ─────────────────────────────────────────────────

class Board:
    """Read once, then it answers: may this team take this player, and who is next?

    In the lobby there is no roster shape yet, so ask it only after kick-off.
    """

    def __init__(self, league_id, draft):
        self.league_id = league_id
        self.draft_id = draft["id"]
        setup = json.loads(draft["setup_json"])          # frozen at kick-off
        self.slots = setup.get("slots", [])
        points = setup.get("points", {})

        self.owner = {}                                  # {item: team that drafted them}
        self.items = {seat["team_id"]: [] for seat in get_seats(league_id, draft["id"])}
        for row in db.query("SELECT * FROM draft_selections WHERE league_id = ? AND draft_id = ? ORDER BY turn_no",
                            (league_id, draft["id"])):
            item = item_of(row["player_id"], row["pro_team_id"])
            self.owner[item] = row["team_id"]
            self.items[row["team_id"]].append((item, row["role"]))

        self.pool = pool(league_id)
        self.free = {item: role for item, role in self.pool.items() if item not in self.owner}
        # Best projected first. The item itself settles a tie, so the order is always the same.
        self.best = sorted(self.free, key=lambda item: (-points.get(key_of(item), 0), item))
        self._answers = {}                               # {(team, role): reason}, because it is asked often

    def roles(self, team_id):
        return [role for _, role in self.items[team_id]]

    def why_not(self, team_id, item):
        """None if the team can draft them, otherwise the reason."""
        if item in self.owner:
            return "taken"
        if item not in self.free:
            return "not_available"
        return self.why_not_role(team_id, self.free[item])

    def why_not_role(self, team_id, role):
        """The same question for any free player of this role."""
        if (team_id, role) not in self._answers:
            self._answers[team_id, role] = self._judge(team_id, role)
        return self._answers[team_id, role]

    def _judge(self, team_id, role):
        with_him = {team: self.roles(team) for team in self.items}
        with_him[team_id] = with_him[team_id] + [role]
        if rosters.fit(self.slots, list(enumerate(with_him[team_id]))) is None:
            return "no_slot"
        left = count_roles(self.free.values())
        left[role] = left.get(role, 0) - 1
        if not can_finish(list(with_him.values()), left, self.slots):
            return "would_strand_a_team"
        return None

    def best_who_fit(self, team_id, how_many):
        found = []
        for item in self.best:
            if self.why_not(team_id, item) is None:
                found.append(item)
                if len(found) == how_many:
                    break
        return found

    def suggestion(self, team_id):
        """What this team gets if time runs out:
            {"item": ("player", 7), "source": "queue", "place": 1}      1st on their list
        source is 'chosen' (selected in the room), 'queue' (their list) or 'auto' (best projected).

        place counts as the room does: only those on the list who are still free and fit. The others stand under
        "Skipped" there and have no number. So whoever goes in from the list is always the 1st on it at that moment,
        also if two others stood above them when the draft began. The feed uses the same number.

        This is the ONLY place that decides it. The page shows this answer and the clock drafts it,
        so the two cannot disagree. None if nobody fits.
        """
        seat = get_seat(self.league_id, self.draft_id, team_id)
        chosen = item_of(seat["chosen_player_id"], seat["chosen_pro_team_id"])
        if chosen and self.why_not(team_id, chosen) is None:
            return {"item": chosen, "source": "chosen", "place": None}

        for item in get_list(self.league_id, self.draft_id, team_id):
            if self.why_not(team_id, item) is None:
                return {"item": item, "source": "queue", "place": 1}

        best = self.best_who_fit(team_id, 1)
        return {"item": best[0], "source": "auto", "place": None} if best else None

    def line_up(self, team_id):
        """[{"slot": "Mid", "item": ("player", 7)}, ...] in roster order. An empty slot has None."""
        placed = rosters.fit(self.slots, self.items[team_id]) or {}
        return [{"slot": slot["slot"], "item": placed.get(slot["slot"])} for slot in self.slots]


def count_roles(roles):
    counts = {}
    for role in roles:
        counts[role] = counts.get(role, 0) + 1
    return counts
