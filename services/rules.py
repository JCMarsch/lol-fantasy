"""Every rule a commissioner can set, in one list.

The form, the checks and the public Rules page all read FIELDS, so they cannot disagree.
A full set of rules is a dict of groups:  {"season": {...}, "scoring": {"kill": 3, ...}, ...}
It is stored as JSON in the table `league_rules`, one row per start date.
"""

import json
from itertools import combinations

from database import connection as db

ROLES = ["Top", "Jungle", "Mid", "ADC", "Support"]

# ── Roster shapes ────────────────────────────────────────────────────────────

STARTERS = [{"slot": role, "roles": [role]} for role in ROLES]
FLEX = {"slot": "Flex", "roles": ROLES}
PRO_TEAM = {"slot": "Team", "roles": ["Team"]}

# A big league can pick a shorter one. shapes_that_fit() says which work for N managers.
SHAPES = {
    "Full (5 roles, Flex, pro team)": STARTERS + [FLEX, PRO_TEAM],
    "Five roles and a pro team":      STARTERS + [PRO_TEAM],
    "Five roles":                     STARTERS,
    "Any four players":               [{"slot": f"Player {i}", "roles": ROLES} for i in range(1, 5)],
    "Any three players":              [{"slot": f"Player {i}", "roles": ROLES} for i in range(1, 4)],
}

# ── The list of settings ─────────────────────────────────────────────────────

# (group, key, kind, default, limits or choices, label)
FIELDS = [
    ("season", "format", "choice", "h2h", ["h2h", "points"],
     "Weekly matchups, or one running table"),
    ("season", "roster", "roster", SHAPES["Full (5 roles, Flex, pro team)"], None,
     "Roster"),
    ("season", "series", "choice", "per_series", ["per_series", "every_game"],
     "A 2-1 series pays the same as a 2-0, or every game counts"),

    ("scoring", "kill",           "number", 3,   (-20, 20), "Kill"),
    ("scoring", "death",          "number", -1,  (-20, 20), "Death"),
    ("scoring", "assist",         "number", 1.5, (-20, 20), "Assist"),
    ("scoring", "cs_per_10",      "number", 0.5, (-20, 20), "10 CS"),
    ("scoring", "win",            "number", 2,   (-20, 20), "Win (player)"),
    ("scoring", "pro_win",        "number", 5,   (-20, 20), "Win (pro team)"),
    ("scoring", "baron",          "number", 1,   (-20, 20), "Baron"),
    ("scoring", "dragon",         "number", 1,   (-20, 20), "Dragon"),
    ("scoring", "sweep_bo3",      "number", 0,   (0, 20),   "2-0 sweep"),
    ("scoring", "sweep_bo5",      "number", 3,   (0, 20),   "3-0 sweep"),
    ("scoring", "deathless_game", "number", 5,   (0, 20),   "Series with a game without deaths"),

    ("lock", "mode", "choice", "week", ["week", "day"],
     "Rosters lock for the match week, or changes count from the next match day"),
    ("lock", "hours_before", "int", 10, (0, 72),
     "Lock this many hours before the first series"),
    ("lock", "hours_after", "int", 12, (3, 48),
     "Unlock this many hours after the last series starts"),

    ("waivers", "mode", "choice", "weekly_run", ["weekly_run", "rolling", "first_come"],
     "Dropped players: one claim run a week, each waits his own time, or first come first served"),
    ("waivers", "hours_before_lock", "int", 2, (1, 72),
     "Claim run: hours before the lock"),
    ("waivers", "hours", "int", 24, (1, 168),
     "Rolling: hours a dropped player waits"),
    ("waivers", "reset_weekly", "bool", True, None,
     "Bottom team first again each week"),
    ("waivers", "free_add_costs_place", "bool", True, None,
     "Adding a free agent sends you to the back"),

    ("trades", "veto", "choice", "managers", ["managers", "commissioner", "none", "no_trades"],
     "Who can stop a trade, or no trades at all"),
    ("trades", "veto_votes", "int", 0, (0, 30),
     "Votes needed (0 = more than half of the other teams)"),
    ("trades", "veto_hours", "int", 24, (0, 96),
     "Hours to object"),
    ("trades", "deadline_week", "int", 0, (0, 60),
     "No trades after week (0 = no deadline)"),

    ("playoffs", "teams", "choice", 4, [0, 2, 3, 4, 5, 6, 7, 8],
     "Teams in the playoffs"),

    ("draft", "order", "choice", "snake", ["snake", "linear"],
     "Order"),
    ("draft", "first_pick", "choice", "random", ["random", "manual", "reverse_last_season"],
     "Who picks first"),
    ("draft", "pick_seconds", "seconds", 90, (10, 86400),
     "Seconds per pick (0 = no clock)"),
    ("draft", "misses_before_autopick", "int", 2, (0, 10),
     "Turns missed in a row while away before the short countdown (0 = never)"),
    ("draft", "autopick_countdown", "int", 15, (10, 120),
     "Countdown for a manager who is away (never for anyone in the room)"),
    ("draft", "quiet_from", "int", -1, (-1, 23),
     "Slow draft: clock stops at this hour (-1 = never)"),
    ("draft", "quiet_to", "int", 8, (0, 23),
     "Slow draft: clock starts again"),
]

# The draft has read these, so changing them later would break rosters. A whole group or one setting.
FIXED_AFTER_DRAFT = {"season.format", "season.roster", "draft"}

# What the form shows first. Everything else sits under "Advanced" with its default filled in.
# "scoring" is the whole group, shown as one table of points.
BASIC = ["season.format", "season.roster", "season.series", "waivers.mode", "trades.veto",
         "playoffs.teams", "draft.order", "draft.first_pick", "draft.pick_seconds", "scoring"]

# A setting is shown only when it does something. setting: (depends on, values that make it matter)
SHOW_IF = {
    "waivers.hours_before_lock":    ("waivers.mode", ["weekly_run"]),
    "waivers.hours":                ("waivers.mode", ["rolling"]),
    "waivers.reset_weekly":         ("waivers.mode", ["weekly_run", "rolling"]),
    "waivers.free_add_costs_place": ("waivers.mode", ["weekly_run", "rolling"]),
    "lock.hours_before":            ("lock.mode", ["week"]),
    "lock.hours_after":             ("lock.mode", ["week"]),
    "trades.veto_votes":            ("trades.veto", ["managers"]),
    "trades.veto_hours":            ("trades.veto", ["managers", "commissioner"]),
    "trades.deadline_week":         ("trades.veto", ["managers", "commissioner", "none"]),
    "playoffs.teams":               ("season.format", ["h2h"]),
}
# Slow drafts are not in the first releases.
NOT_YET = {"draft.quiet_from", "draft.quiet_to"}

PRESETS = {
    "Usual": {},
    "Like 2026": {
        "season":  {"series": "every_game"},
        "waivers": {"mode": "rolling"},
        "trades":  {"veto_votes": 3},
    },
    "Cup": {
        "season":   {"format": "points"},
        "playoffs": {"teams": 0},
        "trades":   {"veto": "no_trades"},
        "waivers":  {"mode": "first_come"},
    },
    "International": {
        "season":   {"format": "points", "roster": STARTERS},
        "playoffs": {"teams": 0},
        "trades":   {"veto": "no_trades"},
        "waivers":  {"mode": "first_come"},
    },
}


class RuleError(ValueError):
    """`.problems` is {setting: sentence}, ready to show next to the form fields."""

    def __init__(self, problems):
        super().__init__("; ".join(f"{name}: {text}" for name, text in problems.items()))
        self.problems = problems


# ── Making and checking a set of rules ───────────────────────────────────────

def make(preset="Usual", limits=True, **changes):
    """A full, checked set of rules: the defaults, then the preset, then your changes.

        make("Cup", scoring={"kill": 4})

    limits=False is only for the 2026 import: what was played is recorded as it was, even if the
    form would not allow that number today.
    """
    rules = {}
    for group, key, _, default, _, _ in FIELDS:
        rules.setdefault(group, {})[key] = default
    for layer in (PRESETS[preset], changes):
        for group, values in layer.items():
            rules.setdefault(group, {}).update(values)
    return check(rules, limits=limits)


def check(rules, teams=None, limits=True):
    """Return clean rules, or raise RuleError. An unknown setting is refused, so a typo cannot be
    saved silently. `teams` = number of managers, once that is known: some limits depend on it."""
    problems, clean, known = {}, {}, set()
    for group, key, kind, default, allowed, _ in FIELDS:
        name = f"{group}.{key}"
        known.add(name)
        value = rules.get(group, {}).get(key, default)
        try:
            value = _check_value(value, kind, allowed, limits)
        except (TypeError, ValueError, OverflowError) as error:
            problems[name] = str(error)
        clean.setdefault(group, {})[key] = value

    for group, values in rules.items():
        for key in values:
            if f"{group}.{key}" not in known:
                problems[f"{group}.{key}"] = "unknown rule"

    if not problems:
        problems = _clashes(clean, teams)
    if problems:
        raise RuleError(problems)
    return clean


def _check_value(value, kind, allowed, limits):
    """The cleaned value, or a ValueError with the sentence for the form."""
    if kind == "choice":
        if value not in allowed:
            raise ValueError(f"choose one of {allowed}")
        return value
    if kind == "bool":
        if not isinstance(value, bool):
            raise ValueError("yes or no")
        return value
    if kind == "roster":
        return _check_roster(value)

    # What is left is a number of some kind.
    value = _to_number(value, whole=kind != "number")
    if kind == "seconds" and value == 0:         # 0 means no clock
        return value
    if limits and not allowed[0] <= value <= allowed[1]:
        raise ValueError(f"must be between {allowed[0]} and {allowed[1]}")
    return value


def _to_number(value, whole):
    """The number, or a ValueError in words that people understand."""
    try:
        number = float(value)
        if not whole:
            return number
        if number == int(number):
            return int(number)
    except (TypeError, ValueError, OverflowError):
        pass
    raise ValueError("must be a whole number" if whole else "must be a number")


def _check_roster(slots):
    """A clean copy. Always a copy: changing one league's roster must not change SHAPES for everyone."""
    if not isinstance(slots, list) or not 1 <= len(slots) <= 15:
        raise ValueError("1 to 15 slots")
    for slot in slots:
        if not isinstance(slot, dict) or set(slot) != {"slot", "roles"}:
            raise ValueError("every slot needs a name and its roles")
        if not isinstance(slot["slot"], str) or not slot["slot"].strip():
            raise ValueError("every slot needs a name")
    names = [slot["slot"] for slot in slots]
    if len(set(names)) != len(names):
        raise ValueError("two slots have the same name")
    for slot in slots:
        roles = slot["roles"]
        if not roles or not set(roles) <= set(ROLES + ["Team"]):
            raise ValueError(f"unknown role in {slot['slot']}")
        if "Team" in roles and len(roles) > 1:
            raise ValueError("a pro team slot holds only a pro team")
    return [{"slot": slot["slot"], "roles": list(slot["roles"])} for slot in slots]


def _clashes(rules, teams):
    """Settings that are fine alone but not together."""
    problems = {}
    playoff_teams = rules["playoffs"]["teams"]
    if rules["season"]["format"] == "points" and playoff_teams:
        problems["playoffs.teams"] = "a running table has no playoffs"
    if rules["lock"]["mode"] == "day" and rules["waivers"]["mode"] == "weekly_run":
        problems["waivers.mode"] = ("a weekly claim run happens before the weekly lock, and you have no "
                                    "weekly lock. Choose rolling or first come")
    if teams:
        if playoff_teams > teams:
            problems["playoffs.teams"] = f"only {teams} teams are in the league"
        voters = max(0, teams - 2)               # the two teams in the trade do not vote
        votes = rules["trades"]["veto_votes"]
        if rules["trades"]["veto"] == "managers" and votes > voters:
            problems["trades.veto_votes"] = (f"only {voters} teams are not in the trade, "
                                             f"so {votes} votes can never be reached")
    return problems


# ── For the form and the draft ───────────────────────────────────────────────

def visible(rules):
    """Names of the settings that matter with these choices, for the form and the Rules page."""
    names = []
    for group, key, *_ in FIELDS:
        name = f"{group}.{key}"
        if name in NOT_YET:
            continue
        if name in SHOW_IF:
            depends_on, values = SHOW_IF[name]
            other_group, other_key = depends_on.split(".")
            if rules[other_group][other_key] not in values:
                continue
        names.append(name)
    return names


def pick_seconds(rules):
    """For drafts.pick_seconds: 0 on the form means no clock, which the table stores as NULL."""
    return rules["draft"]["pick_seconds"] or None


# ── Rules of a league ────────────────────────────────────────────────────────

def for_day(league_id, day):
    """The rules that apply on this day."""
    row = db.one("""SELECT rules_json FROM league_rules
                    WHERE league_id = ? AND applies_from <= ?
                    ORDER BY applies_from DESC LIMIT 1""", (league_id, day))
    return json.loads(row["rules_json"])


def change(league_id, user_id, new_rules, today, now):
    """Save new rules. Returns the first day they apply.

    Before the draft they simply replace the old ones. During the season they start with the next
    week that has not begun, and the change is written in the league log.
    """
    from services import weeks                   # here and not at the top, because weeks.py imports this file

    with db.transaction():
        status = db.one("SELECT status FROM leagues WHERE id = ?", (league_id,))["status"]
        teams = db.one("SELECT COUNT(*) FROM fantasy_teams WHERE league_id = ?", (league_id,))[0]
        # While managers are still joining, the number of teams says nothing yet.
        new_rules = check(new_rules, teams if status == "active" else None)

        if status == "setup":
            start, old_rules = "0001-01-01", None
        elif status == "active":
            old_rules = for_day(league_id, "9999-12-31")      # the newest, even if they have not started yet
            _refuse_fixed(old_rules, new_rules)
            start = _next_week_start(league_id, today)
        else:
            raise RuleError({"season": "rules cannot change now"})

        db.query("""INSERT INTO league_rules (league_id, applies_from, rules_json) VALUES (?, ?, ?)
                    ON CONFLICT DO UPDATE SET rules_json = excluded.rules_json""",
                 (league_id, start, json.dumps(new_rules)))
        if old_rules:
            _log_change(league_id, user_id, now, start, old_rules, new_rules)
        # The lock times follow in the same transaction. If two weeks would now overlap, nothing is saved.
        try:
            weeks.set_locks(league_id, now)
        except weeks.WeekError as error:
            raise RuleError({"lock.hours_before": str(error)}) from error
    return start


def _next_week_start(league_id, today):
    row = db.one("SELECT MIN(starts_on) AS day FROM fantasy_weeks WHERE league_id = ? AND starts_on > ?",
                 (league_id, today))
    if not row["day"]:
        raise RuleError({"season": "there is no later week for a change to start in"})
    return row["day"]


def _differences(old, new):
    """{setting: [old value, new value]} for everything that changed."""
    return {f"{group}.{key}": [old[group][key], new[group][key]]
            for group in old for key in old[group] if old[group][key] != new[group][key]}


def _refuse_fixed(old, new):
    problems = {name: "fixed once the draft has started" for name in _differences(old, new)
                if name in FIXED_AFTER_DRAFT or name.split(".")[0] in FIXED_AFTER_DRAFT}
    if problems:
        raise RuleError(problems)


def _log_change(league_id, user_id, now, start, old, new):
    changed = _differences(old, new)
    if not changed:
        return
    words = ", ".join(f"{name} {before} to {after}" for name, (before, after) in changed.items())
    db.query("""INSERT INTO league_log (league_id, at, user_id, action, message, detail)
                VALUES (?, ?, ?, 'rules', ?, ?)""",
             (league_id, now, user_id, f"Rules changed from {start}: {words}", json.dumps(changed)))


# ── How many managers fit ────────────────────────────────────────────────────

def shapes_that_fit(pool, teams):
    """{shape name: players left over} for the shapes that work with this many managers.

    pool = how many there are of each role: {"Top": 10, ..., "Support": 10, "Team": 10}
    """
    out = {}
    all_players = sum(pool[role] for role in ROLES)
    for name, slots in SHAPES.items():
        if biggest_league(pool, slots) >= teams:
            player_slots = sum(slot["slot"] != "Team" for slot in slots)
            out[name] = all_players - teams * player_slots
    return out


def biggest_league(pool, roster):
    """How many managers can fill every slot?

    For every group of roles, count the slots that only this group can fill. The group's players
    divided by those slots is a limit, and the smallest limit is the answer (Hall's theorem).
    """
    best = 99
    roles = sorted(pool)
    for size in range(1, len(roles) + 1):
        for group in combinations(roles, size):
            slots_needed = sum(set(slot["roles"]) <= set(group) for slot in roster)
            if slots_needed:
                best = min(best, sum(pool[role] for role in group) // slots_needed)
    return best
