"""Making a league, getting it ready for its draft, closing it, and starting the next season.

The people of a league, their teams and the invites are in services/league_people.py.
Everything about a league is decided by the person who runs it. Nothing here asks the site admin.
"""

import unicodedata
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import clock
from database import connection as db
from database import corrections
from database import leagues as store
from database import pro, users
from helpers import day, kits_of, next_colour, utc_text
from services import draft, matchups, rule_words, rules, scoring, weeks
from services.rosters import match_date

MOST_TEAMS = 20
LONGEST_NAME = 40                                        # of a league
LONGEST_TEAM_NAME = 30                                   # so that it fits on everyone's phone


class LeagueError(ValueError):
    """`.problems` is {field: sentence}, like in rules.RuleError. str(error) is all the sentences in one line."""

    def __init__(self, problems):
        super().__init__(" ".join(problems.values()))
        self.problems = problems


# ── The competitions to choose from ──────────────────────────────────────────

def offered(today):
    """What a league can follow: every competition that is open and not over, with what the form needs to know."""
    found = []
    for competition in pro.competitions():
        match_days = store.match_days(competition["id"])
        last_day = max([competition["ends_on"] or ""] + [one for one, _ in match_days])
        if competition["is_open"] and (not last_day or last_day >= today):
            found.append(facts(competition, match_days, today))
    return sorted(found, key=lambda one: (one["starts_on"] or "9999", one["name"]))


def facts(competition, match_days, today):
    """One competition as the form shows it. `shapes` says for how many managers each roster shape is enough."""
    pool = pool_of(competition["id"])
    return {"id": competition["id"], "name": competition["name"], "region": competition["region"], "kind": competition["kind"],
            "starts_on": competition["starts_on"] or (match_days[0][0] if match_days else None),
            "dates": _dates(competition, match_days),
            "teams": pool["Team"] if pool else 0,
            "players": sum(pool[role] for role in rules.ROLES) if pool else 0,
            "weeks": count_weeks(match_days, competition["kind"], today),
            "shapes": {name: {"most": min(MOST_TEAMS, rules.biggest_league(pool, roster)) if pool else MOST_TEAMS,
                              "players": sum(slot["slot"] != "Team" for slot in roster)}
                       for name, roster in rules.SHAPES.items()}}


def pool_of(competition_id):
    """How many there are of each role: {"Top": 10, ..., "Team": 10}. None if not even the teams are known.
    Before the squads are known we count one player of every role for each pro team."""
    teams = store.teams_still_in(competition_id)
    if not teams:
        return None
    known = store.players_by_role(competition_id)
    pool = {role: known.get(role, 0) if known else teams for role in rules.ROLES}
    return {**pool, "Team": teams}


def _dates(competition, match_days):
    first = competition["starts_on"] or (match_days[0][0] if match_days else None)
    last = competition["ends_on"] or (match_days[-1][0] if match_days else None)
    if not first:
        return "Dates not announced yet"
    text = f"{day(first)} to {day(last)}" if last else f"From {day(first)}"
    return text if competition["dates_confirmed"] or match_days else f"{text}, not confirmed"


def count_weeks(match_days, kind, today):
    """How many weeks are still to come: Monday to Sunday, or one for each stage of an international event.
    The same rule as in weeks.py, which makes the real ones."""
    first_days = {}
    for match_day, stage in match_days:
        monday = date.fromisoformat(match_day) - timedelta(days=date.fromisoformat(match_day).weekday())
        first_days.setdefault(stage if kind == "international" else str(monday), match_day)
    return sum(first_day > today for first_day in first_days.values())


# ── What people type into the forms ──────────────────────────────────────────

def read_rules(form, old_rules):
    """The rules from a form, on top of the old ones. What is not on the form stays as it was.

    A switch that is off sends nothing at all, so the form lists its switches in the hidden field "switches".
    """
    new_rules = {group: dict(values) for group, values in old_rules.items()}
    for group, key, kind, _, allowed, _ in rules.FIELDS:
        name = f"{group}.{key}"
        if kind == "bool":
            if name in form.getlist("switches"):
                new_rules[group][key] = form.get(name) == "1"
        elif name in form:
            new_rules[group][key] = _read_value(form[name].strip(), kind, allowed, old_rules[group][key])
    if new_rules["season"]["format"] == "points":        # the form hides this question then
        new_rules["playoffs"]["teams"] = 0
    return new_rules


def _read_value(text, kind, allowed, old_value):
    """What rules.check() expects. A value that makes no sense is passed on, and check() has the sentence for it."""
    if kind == "roster":
        return rules.SHAPES.get(text, old_value)
    if kind == "choice":
        return next((one for one in allowed if str(one) == text), text)
    return text.replace(",", ".").replace("\u2212", "-")


def read_moment(day_text, time_text, time_zone, now):
    """A day and a time as they were typed, in that person's time zone, as UTC text. None if both are empty."""
    if not day_text:
        return None
    try:
        moment = datetime.fromisoformat(f"{day_text}T{time_text or '19:00'}").replace(tzinfo=ZoneInfo(time_zone))
        in_utc = utc_text(moment)
    except (ValueError, OverflowError):                  # Overflow: the very first or last day a computer knows
        raise LeagueError({"draft_day": "Write the date like 2027-04-03 and the time like 19:00."}) from None
    if in_utc <= now:
        raise LeagueError({"draft_day": "That moment has passed. Pick a later one."})
    return in_utc


def tidy(text):
    """A name without spaces around it, never two in a row, and without signs that nobody can see: with those it
    could look empty, or the same as another one. One of them is allowed, because it holds some emojis together.
    NFC: some devices write an accented letter as two signs. It becomes one, so that the same name is always the same."""
    joiner = "\u200d"
    text = unicodedata.normalize("NFC", text)
    seen = "".join(sign for sign in text if sign.isprintable() or sign.isspace() or sign == joiner)
    return " ".join(seen.split()).strip(" " + joiner)


def clean_name(text, longest, field, what):
    """The tidy name, or a LeagueError if it is too short or too long."""
    name = tidy(text)
    if not 1 <= len(name) <= longest:
        raise LeagueError({field: f"{what} needs 1 to {longest} characters."})
    return name


# ── Making a league ──────────────────────────────────────────────────────────

def create(user_id, name, team_name, competition_id, teams, new_rules, draft_at, now):
    """A new league, run by this person. Returns its id. An empty team_name = they only run it.

    Everything that is wrong is found first, so that the form can show it all at once.
    Sending the form twice gives the same league, not two.
    """
    problems = {}

    def without_error(check, *args):
        try:
            return check(*args)
        except (LeagueError, rules.RuleError) as error:
            problems.update(error.problems)

    name = without_error(clean_name, name, LONGEST_NAME, "name", "The league's name")
    if team_name.strip():
        team_name = without_error(clean_name, team_name, LONGEST_TEAM_NAME, "team_name", "Your team's name")
    competition = without_error(_open_competition, competition_id, now)
    teams = without_error(_number_of_teams, teams)
    new_rules = without_error(rules.check, new_rules, teams)
    if competition and teams and new_rules:
        without_error(_check_players, competition["id"], new_rules["season"]["roster"], teams)
    if problems:
        raise LeagueError(problems)

    with db.transaction():
        already = store.just_made(user_id, name, competition["id"], _a_minute_before(now))
        if already:
            return already["id"]
        league_id = store.add_league(name, competition["name"], teams, users.get(user_id)["time_zone"], user_id, now)
        team_id = store.add_team(league_id, team_name, next_colour([])) if team_name.strip() else None
        store.add_member(league_id, user_id, "commissioner", team_id, now)
        _follow(league_id, competition["id"], new_rules, draft_at, user_id, now)
    return league_id


def _a_minute_before(now):
    return utc_text(datetime.fromisoformat(now.replace("Z", "+00:00")) - timedelta(minutes=1))


def _follow(league_id, competition_id, first_rules, draft_at, user_id, now):
    """What a brand-new league and the next season of an old one have in common."""
    store.add_competition(league_id, competition_id)
    store.add_first_rules(league_id, first_rules)
    try:
        make_weeks(league_id, now)
    except weeks.WeekError:
        pass                                             # nobody loses the league over this: the Weeks page says what is wrong
    if draft_at:
        draft.schedule(league_id, draft_at, user_id)


def _open_competition(competition_id, now):
    today = match_date(now, "UTC")
    if competition_id not in [one["id"] for one in offered(today)]:
        raise LeagueError({"competition_id": "Choose a competition from the list."})
    return pro.competition(competition_id)


def _number_of_teams(text):
    try:
        teams = int(text)
    except (TypeError, ValueError):
        teams = 0
    if not 2 <= teams <= MOST_TEAMS:
        raise LeagueError({"teams": f"A league has 2 to {MOST_TEAMS} managers."})
    return teams


def _check_players(competition_id, roster, teams):
    """Are there enough players for everybody?"""
    pool = pool_of(competition_id)
    most = rules.biggest_league(pool, roster) if pool else MOST_TEAMS
    if teams > most:
        raise LeagueError({"season.roster": f"There are only enough players for {most} managers like this. "
                                            "Choose a shorter line-up or fewer managers."})


# ── Weeks ────────────────────────────────────────────────────────────────────

def make_weeks(league_id, now):
    """Weeks from the fixture list. Before the draft, a week that has begun without us is left out. During the
    season the matchups follow the weeks. Returns how many weeks the league has."""
    with db.transaction():
        played_before = store.played_days(league_id)
        weeks.refresh(league_id, now)
        status = users.league(league_id)["status"]
        if status in ("setup", "drafting"):
            drop_begun_weeks(league_id, now)
        fill_weeks(league_id)
        if status == "active":
            # The dates of a new week can come in together with its first results. Those days were in no week
            # when the results were stored, so nobody has scored them.
            for competition_id, match_day in store.played_days(league_id) - played_before:
                scoring.queue_day(competition_id, match_day, now)
        return len(store.weeks(league_id))


def add_week(league_id, label, starts_on, ends_on, now):
    """A week that the commissioner types, after the last one."""
    with db.transaction():
        weeks.add(league_id, label or f"Week {len(store.weeks(league_id)) + 1}", starts_on, ends_on, now)
        fill_weeks(league_id)


def can_have_test_weeks(league_id):
    """Only before the draft, and only while there is nothing better: no fixtures and no weeks."""
    return (users.league(league_id)["status"] in ("setup", "drafting") and store.competition_of(league_id) is not None
            and bool(store.rule_dates(league_id)) and not store.weeks(league_id) and not weeks.has_fixtures(league_id))


def add_test_weeks(league_id, user_id, now):
    """To try the draft and what comes after it before the fixtures are published. Enough weeks for everybody to
    meet everybody, and for the playoffs, from next Monday on. Returns how many."""
    with db.transaction():
        if not can_have_test_weeks(league_id):
            raise LeagueError({"weeks": "Test weeks are only for a league without weeks and without fixtures, before its draft."})
        today = date.fromisoformat(match_date(now, "UTC"))
        monday = today + timedelta(days=7 - today.weekday())
        rounds = playoff_rounds(rules.for_day(league_id, "9999-12-31")["playoffs"]["teams"])
        number = max(3, len(users.teams_in(league_id)) - 1) + rounds
        weeks.add_stand_ins(league_id, str(monday), number)
        fill_weeks(league_id)
        store.add_log(league_id, user_id, "test_weeks", f"{number} test weeks were added, because no fixtures are published yet.", now)
    return number


def settle_week(league_id, user_id, week_no, seen_from, new_days, now):
    """The commissioner has decided about a week that has lost its matches. new_days = (first, last), or None if it
    keeps the days it has. Returns the sentence for the history."""
    with db.transaction():
        has_lost_matches = week_no in [week["week_no"] for week in weeks.undecided(league_id, now)]
        before = weeks.set_days(league_id, week_no, seen_from, new_days, now)
        try:
            with db.transaction():
                make_weeks(league_id, now)
        except weeks.WeekWithoutMatches:                 # another week still waits for its answer
            fill_weeks(league_id)
        if new_days:
            new = f"has new days: {day(new_days[0])} to {day(new_days[1])}."
            # A week that was typed before its matches are known has not lost any.
            said = f"{before['label']} has no matches any more. It {new}" if has_lost_matches else f"{before['label']} {new}"
        else:
            said = f"{before['label']} has no matches any more. It stays, and counts as it stands."
        store.add_log(league_id, user_id, "week_settled", said, now)
    return said


def fill_weeks(league_id):
    """After a change to the weeks: which of them are playoffs and, once the draft is over, who plays whom."""
    mark_playoffs(league_id)
    if users.league(league_id)["status"] == "active":
        matchups.draw_or_tell(league_id)


def drop_begun_weeks(league_id, now):
    """A league that is made or drafted in the middle of a season starts with the next week, and that is week 1."""
    all_weeks = store.weeks(league_id)
    today = match_date(now, "UTC")
    begun = [week for week in all_weeks if (week["first_start"] and week["first_start"] <= now) or week["ends_on"] < today]
    if not begun or len(begun) == len(all_weeks) or store.has_matchups(league_id):
        return                                           # with no week left, the fixture list would bring them all back
    for week in begun:
        store.drop_week(league_id, week["week_no"])
    for number, week in enumerate(all_weeks[len(begun):], 1):
        store.renumber_week(league_id, week["week_no"], number)
    _move_deadline(league_id, len(begun))


def _move_deadline(league_id, dropped):
    """The last week for trades is kept as a number. When week 3 becomes week 1, it has to follow."""
    if not store.rule_dates(league_id):
        return
    league_rules = rules.for_day(league_id, "9999-12-31")
    if league_rules["trades"]["deadline_week"]:
        league_rules["trades"]["deadline_week"] = max(1, league_rules["trades"]["deadline_week"] - dropped)
        store.save_first_rules(league_id, league_rules)


def playoff_rounds(places):
    """2 teams play one round, 3 or 4 play two, up to 8 play three."""
    rounds = 0
    while 2 ** rounds < places:
        rounds += 1
    return rounds


def mark_playoffs(league_id):
    """The last weeks are the playoffs, one for each round. Once the matchups are drawn, nothing moves any more."""
    all_weeks = store.weeks(league_id)
    if not all_weeks or not store.rule_dates(league_id) or store.has_matchups(league_id):
        return
    rounds = playoff_rounds(rules.for_day(league_id, "9999-12-31")["playoffs"]["teams"])
    store.set_week_kinds(league_id, all_weeks[-1]["week_no"] - rounds + 1)


# ── Ready for the draft? ─────────────────────────────────────────────────────

def checklist(league_id, now):
    """What has to be done before the draft: [{"title", "say", "state", "page"}, ...]

    state is "ok", "todo" (the draft has to wait for it) or "note" (worth knowing). page = where to change it.
    """
    league = users.league(league_id)
    teams = users.teams_in(league_id)
    found = [_check_places(league, teams)]
    if teams:
        found.append(_check_managers(league_id, teams))
    found.append(_check_weeks(league_id, now))
    if store.rule_dates(league_id):
        league_rules = rules.for_day(league_id, "9999-12-31")
        found += _check_rules(league_id, league_rules, len(teams))
    else:
        found.append(_line("Rules", "This league has no rules yet.", "todo", "rules"))
    real_draft = draft.real_draft(league_id)
    has_date = bool(real_draft and real_draft["scheduled_at"])
    found.append(_line("Draft date", "Everyone can see it." if has_date else "Not set yet. You can also start without one.",
                       "ok" if has_date else "note", "draft"))
    return found


def _line(title, say, state, page):
    return {"title": title, "say": say, "state": state, "page": page}


def _check_places(league, teams):
    taken, places = len(teams), league["max_teams"]
    if taken < 2:
        return _line("Teams", "A draft needs at least two teams. Send the others your link.", "todo", "invites")
    if taken < places:
        return _line("Teams", f"{taken} of {places} are in. You can start without the others.", "note", "invites")
    return _line("Teams", f"All {taken} are in.", "ok", "teams")


def _names(names):
    """["Ann", "Ben", "Cat"] -> "Ann, Ben and Cat"."""
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def _check_managers(league_id, teams):
    managed = {member["fantasy_team_id"] for member in store.members(league_id)}
    alone = [team["name"] for team in teams if team["id"] not in managed]
    if alone:
        return _line("Managers", f"Nobody runs {_names(alone)}. {'They pick by themselves' if len(alone) > 1 else 'It picks by itself'} in the draft.",
                     "note", "teams")
    return _line("Managers", "Every team has a manager.", "ok", "members")


def _check_weeks(league_id, now):
    today = match_date(now, "UTC")
    to_come = [week for week in store.weeks(league_id)
               if week["ends_on"] >= today and (not week["first_start"] or week["first_start"] > now)]
    if not to_come:
        what_to_do = "Only trying things out? Add test weeks." if can_have_test_weeks(league_id) else "They come from the fixture list, or you can type them."
        return _line("Weeks", f"There are no weeks to play yet. {what_to_do}", "todo", "weeks")
    first = to_come[0]
    return _line("Weeks", f"{len(to_come)} to play. The first is {day(first['starts_on'])} to {day(first['ends_on'])}.", "ok", "weeks")


def _check_rules(league_id, league_rules, teams):
    found = []
    if teams < 2:
        return found                                     # too early to say
    try:
        rules.check(league_rules, teams)
        found.append(_line("Rules", "They fit the number of teams.", "ok", "rules"))
    except rules.RuleError as error:
        problems = [f"{rule_words.QUESTIONS[name][0].rstrip('?')}: {rule_words.sentence(text)}" for name, text in error.problems.items()]
        found.append(_line("Rules", " ".join(problems), "todo", "rules"))

    competition = store.competition_of(league_id)
    try:
        _check_players(competition["id"] if competition else None, league_rules["season"]["roster"], teams)
        found.append(_line("Players", "There are enough for everyone.", "ok", "rules"))
    except LeagueError as error:
        found.append(_line("Players", str(error), "todo", "rules"))

    rounds = playoff_rounds(league_rules["playoffs"]["teams"])
    weeks_there = len(store.weeks(league_id))
    if rounds and 0 < weeks_there <= rounds:
        found.append(_line("Playoffs", f"They need {rounds} week{'s' if rounds > 1 else ''}, and the season has only {weeks_there}. "
                           "Choose fewer teams for them, or none.", "todo", "rules"))
    return found


def save_settings(league_id, user_id, name, teams, new_rules, today, now):
    """The settings form. Before the draft everything can change, afterwards only what the draft has not used.
    teams = None once the draft is set up. Returns the first day the new rules apply, or None if no rule is new."""
    with db.transaction():
        league = users.league(league_id)
        store.set_name(league_id, clean_name(name, LONGEST_NAME, "name", "The league's name"))
        if league["status"] == "setup":
            teams = _number_of_teams(teams)
            there = len(users.teams_in(league_id))
            if teams < there:
                raise LeagueError({"teams": f"{there} teams are in already."})
            rules.check(new_rules, teams)                # rules.change() counts the teams only during the season
            competition = store.competition_of(league_id)
            if competition:
                _check_players(competition["id"], new_rules["season"]["roster"], teams)
            store.set_max_teams(league_id, teams)
        elif league["status"] == "active":
            old_rules = rules.for_day(league_id, "9999-12-31")
            new_rules = rules.check(new_rules)
            if new_rules == old_rules:
                return None                              # only the name: that works in the last week too
            if new_rules["playoffs"] != old_rules["playoffs"] and store.has_matchups(league_id):
                start = rules.change(league_id, user_id, new_rules, today, now)
                _draw_other_playoffs(league_id)
                return start
        start = rules.change(league_id, user_id, new_rules, today, now)
        mark_playoffs(league_id)
        return start


def _draw_other_playoffs(league_id):
    """More or fewer teams in the playoffs, although the matchups are drawn already. draw() reads the new rules."""
    if matchups.playoffs_are_set(league_id):
        raise LeagueError({"playoffs.teams": "The teams in the playoffs are known already, so this can't change any more."})
    try:
        matchups.draw(league_id)
    except matchups.MatchupError as error:
        raise LeagueError({"playoffs.teams": str(error)}) from None


def start_season(league_id, user_id):
    """The commissioner is done with the setup: from here on the draft can start.

    No new teams and no other rules from now on. The weeks that have begun meanwhile are left out.
    Sending the form twice does no harm, and it is right to call this again just before the first pick: more
    weeks can have begun since. Returns the id of the draft.
    """
    now = utc_text(clock.now_utc())
    with db.transaction():
        status = users.league(league_id)["status"]
        if status == "drafting":
            drop_begun_weeks(league_id, now)
            mark_playoffs(league_id)
            return draft.open_lobby(league_id, user_id)
        if status != "setup":
            raise LeagueError({"league": "The season has already started."})
        missing = {line["page"]: line["say"] for line in checklist(league_id, now) if line["state"] == "todo"}
        if missing:
            raise LeagueError(missing)
        drop_begun_weeks(league_id, now)
        mark_playoffs(league_id)
        draft_id = draft.open_lobby(league_id, user_id)
        store.end_invites(league_id, None)
        store.set_status(league_id, "drafting")
        store.add_log(league_id, user_id, "setup_done", "The setup is done. The draft can start.", now)
        return draft_id


def back_to_setup(league_id, user_id):
    """Somebody wants to join after all, or a rule is wrong. Possible until the first pick is on the clock."""
    with db.transaction():
        real_draft = draft.real_draft(league_id)
        if users.league(league_id)["status"] != "drafting" or (real_draft and real_draft["status"] != "lobby"):
            raise LeagueError({"league": "The draft has started, so the setup can't change any more."})
        store.set_status(league_id, "setup")
        store.add_log(league_id, user_id, "setup_open", "The setup is open again.", utc_text(clock.now_utc()))


# ── Closing a league ─────────────────────────────────────────────────────────

def likely_champion(league_id):
    """The team the closing form suggests: the winner of the final, or the top of the table. None = no idea."""
    if not store.rule_dates(league_id):
        return None
    if rules.for_day(league_id, "9999-12-31")["playoffs"]["teams"]:
        return store.winner_of_the_final(league_id)
    table = matchups.standings(league_id)
    return table[0]["team_id"] if table and table[0]["points"] else None


def unfinished(league_id):
    """Sentences about what is not over yet. The commissioner may close the league anyway."""
    status = users.league(league_id)["status"]
    if status in ("setup", "drafting"):
        return ["The season never started. Close the league only if you are giving it up."]
    open_weeks = [week["label"] for week in store.weeks(league_id) if not week["finalised_at"]]
    if not open_weeks:
        return []
    return [f"{open_weeks[0]} is not final yet." if len(open_weeks) == 1
            else f"{len(open_weeks)} weeks are not final yet, from {open_weeks[0]} on."]


def close(league_id, user_id, champion_team_id, now):
    """The season is over: nothing in it can change any more. People can still be let in to look at it."""
    with db.transaction():
        if users.league(league_id)["status"] == "complete":
            return
        real_draft = draft.real_draft(league_id)
        if real_draft and real_draft["status"] in ("running", "paused"):
            raise LeagueError({"league": "The draft is running. Finish it first."})
        if store.days_to_score(league_id):
            raise LeagueError({"league": "Some points are still being worked out. Try again in a few minutes."})
        teams = {team["id"]: team["name"] for team in users.teams_in(league_id)}
        if champion_team_id is not None and champion_team_id not in teams:
            raise LeagueError({"champion": "Choose a team from this league."})
        store.cancel_what_is_open(league_id, now)
        store.end_invites(league_id, None)               # a link to start a team is not a link to look around
        won = f" {teams[champion_team_id]} won it." if champion_team_id else ""
        store.add_log(league_id, user_id, "league_closed", f"The season is over.{won}", now)
        store.finish(league_id, champion_team_id, now)


def reopen(league_id, user_id, now):
    """For the site admin, to put a mistake right. The commissioner has to close the season again afterwards."""
    with db.transaction():
        league = users.league(league_id)
        if league is None or league["status"] != "complete":
            raise LeagueError({"league": "This season isn't over."})
        # A league that was given up before its draft has no season to go on with. It goes back to the setup.
        real_draft = draft.real_draft(league_id)
        was_drafted = real_draft is not None and real_draft["status"] == "complete"
        store.reopen(league_id, "active" if was_drafted else "setup")
        said = "The season was opened again by the person who runs this site."
        # Nothing was scored while it was over, so what was put right in the meantime counts only now.
        days = corrections.days_changed_since(league_id, league["completed_at"]) if was_drafted else set()
        for competition_id, match_day in sorted(days):
            scoring.queue_day(competition_id, match_day, now)
        if days:
            said += " Results that were put right since it ended count now."
        store.add_log(league_id, user_id, "league_reopened", said, now)


# ── The next season ──────────────────────────────────────────────────────────

def who_comes_along(league_id):
    """Everybody who was in the league while it was played. Somebody who was let in later, only to look at the
    finished season, does not end up in the next one."""
    closed_at = users.league(league_id)["completed_at"]
    return [member for member in store.members(league_id)
            if member["fantasy_team_id"] or member["role"] == "commissioner" or member["joined_at"] < closed_at]


def next_season(league_id, user_id, competition_id, draft_at, now):
    """A new league with the same people, names, crests and rules. Returns its id.

    The usual crest belongs to a team's place in the league, so the teams are made in the same order again.
    Sending the form twice gives the same league, not two.
    """
    with db.transaction():
        already = store.next_league(league_id)
        if already:
            return already["id"]
        old = users.league(league_id)
        if old["status"] != "complete":
            raise LeagueError({"league": "Close this season first."})
        competition = _open_competition(competition_id, now)
        teams = users.teams_in(league_id)
        new_id = store.add_league(old["name"], competition["name"], max(old["max_teams"], len(teams), 2), old["time_zone"],
                                  user_id, now, previous_league_id=league_id)
        kits = kits_of(teams)
        new_team = {team["id"]: store.add_team(new_id, team["name"], kits[team["id"]][0]) for team in teams}
        for old_id, its_new_id in new_team.items():
            store.copy_crest(league_id, old_id, new_id, its_new_id)
        for member in who_comes_along(league_id):
            store.add_member(new_id, member["user_id"], member["role"], new_team.get(member["fantasy_team_id"]), now)
        _follow(new_id, competition["id"], carried_rules(league_id), draft_at, user_id, now)
        return new_id


def carried_rules(league_id):
    """The newest rules of this league, as next season starts with them.

    A number that the form no longer allows goes back to the usual one. A trade deadline is a week of the old
    season, so it is not carried over.
    """
    if not store.rule_dates(league_id):
        return rules.make()
    old_rules = rules.for_day(league_id, "9999-12-31")
    old_rules["trades"]["deadline_week"] = 0
    try:
        return rules.check(old_rules)
    except rules.RuleError as error:
        usual = rules.make()
        for name in error.problems:
            group, key = name.split(".")
            if key in usual.get(group, {}):
                old_rules[group][key] = usual[group][key]
            else:
                del old_rules[group][key]
        return rules.check(old_rules)


# ── The history page ─────────────────────────────────────────────────────────

def happened(league_id):
    """Moves and trades that went through, the newest first."""
    given = {}                                           # (trade, giver) -> [names]
    for row in store.traded(league_id):
        given.setdefault((row["trade_id"], row["giver_id"]), []).append(row)
    lines = [{"kind": "move", **dict(row)} for row in store.done_moves(league_id)]
    for trade in store.done_trades(league_id):
        lines.append({"kind": "trade", **dict(trade), "gave": given.get((trade["id"], trade["from_team_id"]), []),
                      "got": given.get((trade["id"], trade["to_team_id"]), [])})
    return sorted(lines, key=lambda line: line["at"], reverse=True)


def champions(league_id):
    """The winners of the seasons before this one and of this one, the newest first."""
    found, seen = [], set()
    while league_id and league_id not in seen:
        seen.add(league_id)
        season = store.champion_of(league_id)
        if season["team_name"]:
            found.append(season)
        league_id = season["previous_league_id"]
    return found


def coming_changes(league_id, today):
    """Rule changes that are saved but have not started yet: [(first day, ["Kill: 3 to 4", ...]), ...]"""
    found = []
    before = rules.for_day(league_id, today)
    for start in sorted(store.rule_dates(league_id)):
        if start > today:
            after = rules.for_day(league_id, start)
            lines = rule_words.changes(rule_words.differences(before, after))
            if lines:                                    # none if a change was taken back before it started
                found.append((start, lines))
            before = after
    return found
