"""The league's rules in plain words: the questions of the form, the Rules page and the lines in the history.

services/rules.py says which settings there are and what is allowed. This file only gives them words, so a
new setting needs a line in both. A test checks that none is missing here.
"""

import re

from services import rules

# ── The form ─────────────────────────────────────────────────────────────────

# setting: [(what is stored, the answer in a few words, what it means)]
CHOICES = {
    "season.format": [
        ("h2h", "Head to head", "You play one other manager each week. Wins decide the table."),
        ("points", "Points table", "Everyone against everyone. Your points add up from week to week. Suits short cups and events.")],
    "season.series": [
        ("per_series", "Every match pays the same", "In a 2-1 each of the three games counts for two thirds, so it pays like a 2-0."),
        ("every_game", "Every game counts in full", "A 2-1 is three games of points and a 2-0 is two.")],
    "lock.mode": [
        ("week", "For the whole week", "Once, before the first match. The same line-up all week."),
        ("day", "Day by day", "A change counts from the next match day. More to do.")],
    "waivers.mode": [
        ("weekly_run", "One claim run a week", "Everyone sends in their claims, and they are settled together before the line-ups lock."),
        ("rolling", "Each dropped player waits a while", "Everyone can claim them until their time is up. The first in the claim order gets them."),
        ("first_come", "First come, first served", "A dropped player can be added at once.")],
    "trades.veto": [
        ("managers", "The other managers", "A trade waits a while. If enough of the others object, it's off."),
        ("commissioner", "Only whoever runs the league", "A trade waits a while, and only they can stop it."),
        ("none", "Nobody", "A trade goes through as soon as both sides agree."),
        ("no_trades", "No trades in this league", "")],
    "draft.order": [
        ("snake", "Snake", "The order turns round after every round. The fairest for most leagues."),
        ("linear", "The same every round", "Whoever picks first always picks first.")],
    "draft.first_pick": [
        ("random", "Drawn at random", ""),
        ("manual", "Set by hand in the draft lobby", ""),
        ("reverse_last_season", "Last season's table, last place first", "")],
    "draft.pick_seconds": [(0, "No clock", ""), (30, "30 seconds", ""), (45, "45 seconds", ""), (60, "1 minute", ""),
                           (90, "90 seconds", ""), (120, "2 minutes", ""), (180, "3 minutes", ""), (300, "5 minutes", "")],
}

# setting: (question on the form, a line under it)
QUESTIONS = {
    "season.format": ("How does somebody win?", ""),
    "season.roster": ("Who is in each team?", ""),
    "season.series": ("How are longer matches paid?", ""),
    "playoffs.teams": ("Teams in the playoffs", "None means the table decides the winner"),
    "lock.mode": ("When do line-ups lock?", ""),
    "lock.hours_before": ("Lock before the first match", "Hours"),
    "lock.hours_after": ("Open again after the last match starts", "Hours"),
    "scoring.kill": ("Kill", ""), "scoring.death": ("Death", ""), "scoring.assist": ("Assist", ""),
    "scoring.cs_per_10": ("Every 10 CS", ""), "scoring.win": ("Win", ""),
    "scoring.pro_win": ("Win", ""), "scoring.baron": ("Baron", ""), "scoring.dragon": ("Dragon", ""),
    "scoring.deathless_game": ("A game without a death", "Once for each match"),
    "scoring.sweep_bo3": ("2-0 win", "Best of three"), "scoring.sweep_bo5": ("3-0 win", "Best of five"),
    "waivers.mode": ("When somebody is dropped", ""),
    "waivers.hours_before_lock": ("Settle the claims before the lock", "Hours"),
    "waivers.hours": ("A dropped player waits", "Hours"),
    "waivers.reset_weekly": ("Bottom of the table claims first again each week", ""),
    "waivers.free_add_costs_place": ("Adding a free player sends you to the back of the claim order", ""),
    "trades.veto": ("Who can stop a trade?", ""),
    "trades.veto_votes": ("Objections that stop a trade", "0 means more than half of the others"),
    "trades.veto_hours": ("Time to object", "Hours"),
    "trades.deadline_week": ("No more trades after", ""),
    "draft.order": ("Pick order", ""),
    "draft.first_pick": ("Who picks first?", ""),
    "draft.pick_seconds": ("Time for each pick", ""),
    "draft.misses_before_autopick": ("Turns missed before the computer helps", "In a row, while they are away. 0 means never"),
    "draft.autopick_countdown": ("Then their time for each pick", "Seconds. Never for anybody who is in the room"),
}

PLAYER_POINTS = ["kill", "death", "assist", "cs_per_10", "win"]
TEAM_POINTS = ["pro_win", "baron", "dragon", "deathless_game", "sweep_bo3", "sweep_bo5"]

# (key, title, the settings shown at once, the settings under "Advanced")
SECTIONS = [
    ("season", "Season", ["season.format", "playoffs.teams"], []),
    ("lineup", "Line-up and lock", ["season.roster"], ["lock.mode", "lock.hours_before", "lock.hours_after"]),
    ("scoring", "Scoring", ["scoring", "season.series"], []),
    ("adding", "Adding players", ["waivers.mode"],
     ["waivers.hours_before_lock", "waivers.hours", "waivers.reset_weekly", "waivers.free_add_costs_place"]),
    ("trades", "Trades", ["trades.veto"], ["trades.veto_votes", "trades.veto_hours", "trades.deadline_week"]),
    ("draft", "Draft", ["draft.order", "draft.first_pick", "draft.pick_seconds"],
     ["draft.misses_before_autopick", "draft.autopick_countdown"]),
]


def shape_name(roster):
    """The name of this roster shape, or None if the form does not offer it."""
    return next((name for name, slots in rules.SHAPES.items() if slots == roster), None)


def shape_words(name):
    """"Full (5 roles, Flex, pro team)" -> what the form calls it, and what is in it."""
    return {"Full (5 roles, Flex, pro team)": ("Five roles, a flex and a pro team", "Flex is one more player from any role."),
            "Five roles and a pro team": ("Five roles and a pro team", "The pro team scores for its own wins, barons and dragons."),
            "Five roles": ("Five roles", "Top, Jungle, Mid, Bot and Support."),
            "Any four players": ("Any four players", "From any role. For many managers."),
            "Any three players": ("Any three players", "From any role. For a lot of managers.")}[name]


def roster_words(roster):
    """"Top, Jungle, Mid, Bot, Support and a pro team"."""
    if not any(slot["slot"] in ("Top", "Mid") for slot in roster):
        return f"{len(roster)} players from any role"
    called = {"ADC": "Bot", "Team": "a pro team", "Flex": "one more from any role"}
    return _list([called.get(slot["slot"], slot["slot"]) for slot in roster])


SHAPE_NAMES = list(rules.SHAPES)


def limits(name):
    """(lowest, highest) for the buttons beside a number. rules.py is the judge, this is only for comfort."""
    return next(allowed for group, key, _, _, allowed, _ in rules.FIELDS if f"{group}.{key}" == name)


def first_picks(has_last_season):
    """A league without a season before this one can't take its order from it."""
    return [(one, words) for one, words, _ in CHOICES["draft.first_pick"] if has_last_season or one != "reverse_last_season"]


def pick_times(value):
    """The times to choose from. A time that is not on the list is kept, or saving the form would change it."""
    times = [(one, words) for one, words, _ in CHOICES["draft.pick_seconds"]]
    return times if value in dict(times) else times + [(value, value_words("draft.pick_seconds", value))]


def deadlines(weeks, value):
    """No deadline, or one of the league's own weeks."""
    choices = [(0, "No deadline")] + [(week["week_no"], week["label"]) for week in weeks or []]
    return choices if value in dict(choices) else choices + [(value, f"Week {value}")]


def up_to(most):
    """[(2, "2"), ..., (8, "8")]"""
    return [(number, str(number)) for number in range(2, most + 1)]


def plain_number(value):
    """3.0 -> "3", for a field that people type into. What somebody typed wrongly is shown again as it was."""
    return value if isinstance(value, str) else f"{value:g}"


def advanced_now(names, league_rules):
    """How the settings under "Advanced" stand, so that nobody has to open it to know. Only those that do something."""
    shown = [name for name in names if name in rules.visible(league_rules)]
    lines = []
    for name in shown[:3]:
        group, key = name.split(".")
        lines.append(f"{QUESTIONS[name][0].rstrip('?')}: {_lower(str(value_words(name, league_rules[group][key])))}")
    return ". ".join(lines)


# ── The Rules page ───────────────────────────────────────────────────────────

def page(league_rules, teams):
    """[(title, [(question, answer, a line of explanation), ...]), ...] for everything but the points."""
    rows = [("Season", _season(league_rules)), ("Line-up", _line_up(league_rules)),
            ("Adding players", _adding(league_rules["waivers"])), ("Trades", _trades(league_rules["trades"], teams)),
            ("Draft", _draft(league_rules["draft"]))]
    return rows


def _answer(name, value):
    """(answer, meaning) of a setting that is a choice."""
    known = ((words, meaning) for one, words, meaning in CHOICES[name] if one == value)
    return next(known, (str(value), ""))


def _season(league_rules):
    rows = [("Who wins", *_answer("season.format", league_rules["season"]["format"]))]
    places = league_rules["playoffs"]["teams"]
    if league_rules["season"]["format"] == "h2h":
        rows.append(("Playoffs", f"The best {places} teams" if places else "None",
                     "They play in the last weeks, and the winner is the champion." if places
                     else "The top of the table is the champion."))
    return rows


def _line_up(league_rules):
    lock = league_rules["lock"]
    rows = [("Each team has", _capital(roster_words(league_rules["season"]["roster"])), "Everybody in the team scores. There is no bench.")]
    if lock["mode"] == "week":
        rows.append(("Line-ups lock", f"{_hours(lock['hours_before'])} before the week's first match", "Nobody can change their team after that."))
        rows.append(("They open again", f"{_hours(lock['hours_after'])} after the week's last match starts", ""))
    else:
        rows.append(("Line-ups lock", *_answer("lock.mode", "day")))
    rows.append(("If a match is moved", "It counts in the week it is played", ""))
    rows.append(("If a match is not played", "It scores nothing for anyone", "A win without a game counts for the pro standings only."))
    return rows


def _adding(waivers):
    answer, meaning = _answer("waivers.mode", waivers["mode"])
    rows = [("When somebody is dropped", answer, meaning)]
    if waivers["mode"] == "weekly_run":
        rows.append(("Claims are settled", f"{_hours(waivers['hours_before_lock'])} before the line-ups lock", ""))
    if waivers["mode"] == "rolling":
        rows.append(("They wait", _hours(waivers["hours"]), ""))
    if waivers["mode"] != "first_come":
        rows.append(("Who claims first", "Bottom of the table first" if waivers["reset_weekly"] else "Whoever has waited longest",
                     "The order starts again each week. " * waivers["reset_weekly"] + "A claim that works sends you to the back."))
        rows.append(("Adding a free player", "Sends you to the back too" if waivers["free_add_costs_place"]
                     else "Costs you nothing", ""))
    return rows


def _trades(trades, teams):
    answer, meaning = _answer("trades.veto", trades["veto"])
    if trades["veto"] == "no_trades":
        return [("Trades", "None", "")]
    rows = [("Who can stop a trade", answer, meaning)]
    if trades["veto"] == "managers":
        rows.append(("Objections needed", *_votes(trades["veto_votes"], teams)))
    if trades["veto"] in ("managers", "commissioner"):
        rows.append(("Time to object", _hours(trades["veto_hours"]), ""))
    rows.append(("Last week for trades", f"Week {trades['deadline_week']}" if trades["deadline_week"] else "No deadline", ""))
    return rows


def _votes(votes, teams):
    others = max(0, teams - 2)                           # the two teams in the trade do not vote
    if votes:
        return str(votes), f"The {others} managers who are not in the trade can object." if others > 1 else ""
    if not others:
        return "Nobody else is there to object", ""
    return str(others // 2 + 1), f"More than half of the {others} managers who are not in the trade." if others > 1 else ""


def _draft(draft):
    rows = [("Pick order", *_answer("draft.order", draft["order"])),
            ("Who picks first", _answer("draft.first_pick", draft["first_pick"])[0], ""),
            ("Time for each pick", seconds(draft["pick_seconds"]), "If it runs out, the first free player on your list is picked, or the best one left.")]
    if not draft["pick_seconds"]:
        return rows[:2] + [("Time for each pick", "As long as they need", "")]
    if draft["misses_before_autopick"]:
        misses = draft["misses_before_autopick"]
        rows.append(("If somebody is away", f"{seconds(draft['autopick_countdown'])} for each pick",
                     f"After {misses} missed turn{'s in a row' if misses > 1 else ''}. It ends as soon as they are back."))
    return rows


def example(scoring):
    """A made-up game and what it pays: {"said": "8 kills, ...", "parts": [24, -2, ...], "total": 45.9}"""
    parts = [8 * scoring["kill"], 2 * scoring["death"], 4 * scoring["assist"], 31.8 * scoring["cs_per_10"], scoring["win"]]
    return {"said": "8 kills, 2 deaths, 4 assists, 318 CS and the win",
            "parts": [round(part, 2) for part in parts], "total": round(sum(parts), 2)}


# ── The history ──────────────────────────────────────────────────────────────

def differences(old, new):
    """{"scoring.kill": [3, 4]} for everything that is not the same in two sets of rules."""
    return {f"{group}.{key}": [old[group][key], new[group][key]]
            for group in new for key in new[group] if old[group][key] != new[group][key]}


def changes(detail):
    """What a rule change did, from the log: {"scoring.kill": [3, 4]} -> ["Kill: 3 to 4"]"""
    return [f"{_long_name(name)}: {value_words(name, before)} to {_lower(value_words(name, after))}"
            for name, (before, after) in detail.items() if name in QUESTIONS]


def _long_name(name):
    if name in ("scoring.win", "scoring.pro_win"):       # both are only "Win" on the form, each in its own table
        return "Win for a player" if name == "scoring.win" else "Win for a pro team"
    return QUESTIONS[name][0].rstrip("?")


def value_words(name, value):
    if name == "season.roster":
        return _capital(roster_words(value))
    if name == "draft.pick_seconds":
        return seconds(value)
    if name in CHOICES:
        return _answer(name, value)[0]
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, str):                           # typed wrongly, and shown again with an error
        return value
    if name == "trades.deadline_week":
        return f"Week {value}" if value else "No deadline"
    if name == "playoffs.teams" and not value:
        return "None"
    if name == "trades.veto_votes" and not value:
        return "More than half of the others"
    if name.endswith(("hours", "hours_before", "hours_after", "hours_before_lock")):
        return _hours(value)
    return number(value)


# ── Small words ──────────────────────────────────────────────────────────────

def number(value):
    """3.0 -> "3", 1.5 -> "1.5", with a real minus."""
    return f"{value:g}".replace("-", "\u2212")


def seconds(value):
    if not isinstance(value, int):
        return str(value)
    if not value:
        return "No clock"
    if value % 60 or value == 60:
        return "1 minute" if value == 60 else f"{value} seconds"
    return f"{value // 60} minutes"


def _hours(value):
    return "1 hour" if value == 1 else f"{value} hours"


def _capital(text):
    return text[:1].upper() + text[1:]


def _lower(text):
    return text[:1].lower() + text[1:]


def _list(words):
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def sentence(problem):
    """"must be a whole number" -> "Must be a whole number.", for the line under a field."""
    if problem.startswith("choose one of"):              # rules.py writes its list as the code has it: ['h2h', 'points']
        problem = re.sub(r"[\[\]']", "", problem.replace("choose one of", "choose one of these:"))
    text = _capital(problem)
    return text if text.endswith(".") else text + "."
