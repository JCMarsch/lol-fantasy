"""Running a league, the two pages everybody can read (rules and history), and what a manager's own team is called.

Everything under /l/<number>/manage is for the league's commissioner. The rest is for all members.
The forms that still work in a finished league carry @also_when_finished: people, invites, next season.
"""

import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import abort, flash, g, redirect, render_template, request, url_for

import clock
import helpers
import pictures
from blueprints._league import also_when_finished, commissioner_required, league_blueprint, manager_required
from database import leagues as store
from database import users
from services import draft, league_people, leagues, matchups, moves, notify, rosters, rule_words, rules, weeks
from services.draft_board import DraftError
from services.leagues import LeagueError

bp = league_blueprint("manage", __name__)

SHORT_HISTORY = 40


# ── Small helpers ────────────────────────────────────────────────────────────

def _now():
    return helpers.utc_text(clock.now_utc())


def _today():
    """Today where this league's matches are played."""
    competition = store.competition_of(g.league["id"])
    return rosters.match_date(_now(), competition["time_zone"] if competition else "UTC")


def _rules(day="9999-12-31"):
    """The rules of this league on that day, or None if it has none yet. Without a day: the newest."""
    return rules.for_day(g.league["id"], day) if store.rule_dates(g.league["id"]) else None


def _is(*statuses):
    return g.league["status"] in statuses


def _tell_everyone(kind, text, page):
    others = [one["user_id"] for one in store.members(g.league["id"]) if one["user_id"] != g.user["id"]]
    notify.send(others, g.league["id"], kind, text, url_for(page))


def _tell_the_date(league_id, moment, key=None):
    """When the draft is, to each person in their own time. key: see notify.send_once()."""
    for one in store.members(league_id):
        if one["user_id"] != g.user["id"]:
            zone = users.get(one["user_id"])["time_zone"]
            notify.send_once([one["user_id"]], league_id, "draft", f"The draft is on {helpers.when(moment, zone)}.",
                             url_for("draft.room", league_id=league_id), key)


def _tell_about_next_season(league_id, moment):
    """With keys, because the form can be sent twice at the same moment."""
    others = [one["user_id"] for one in store.members(league_id) if one["user_id"] != g.user["id"]]
    notify.send_once(others, league_id, "league", "The next season is ready, and you're in it.",
                     url_for("manage.read_rules", league_id=league_id), key=f"next:{league_id}")
    if moment:
        _tell_the_date(league_id, moment, key=f"first-date:{league_id}")


def _champion(role):
    """The champion at the top of the page: the favourite of the player who has this role in your team, or in any team."""
    if not pictures.show_art():
        return ""
    in_the_role = [row for row in store.owned(g.league["id"]) if row["role"] == role]
    in_the_role.sort(key=lambda row: not g.team or row["fantasy_team_id"] != g.team["id"])
    if not in_the_role:
        return ""
    look = pictures.looks().get(("player", in_the_role[0]["player_id"]))
    return look["champion"] if look else ""              # somebody who has left the competition has no look


def _show(template, section, **values):
    """An Admin page: with the list of sections beside it."""
    return render_template(f"manage/{template}.html", section=section, sections=_sections(), champion=_champion("ADC"), **values)


def _done(message, page, **values):
    flash(message)
    return redirect(url_for(f"manage.{page}", **values))


def _refused(error, page, **values):
    flash(rule_words.sentence(str(error)), "error")
    return redirect(url_for(f"manage.{page}", **values))


def _sections():
    """[(key, title, how it stands now, address)], what matters at this moment and nothing else."""
    league_id = g.league["id"]
    members, all_weeks = store.members(league_id), store.weeks(league_id)
    managed = {member["fantasy_team_id"] for member in members}
    alone = sum(team["id"] not in managed for team in g.teams)
    rows = [("members", "Managers", f"{len(members)} in the league"),
            ("teams", "Teams", f"{alone} without a manager" if alone else "Whose team is whose, and what they are called"),
            ("invites", "Invites", _invites_now())]
    if not _is("complete"):
        rows.append(("rules", "Rules", _rules_now()))
        rows.append(("weeks", "Weeks", _weeks_now(all_weeks)))
    if _is("setup", "drafting"):
        rows.append(("draft", "Draft date", _draft_now()))
    if _is("active"):
        rows.append(("rosters", "Correct a team", "Put something right that went wrong"))
    if _is("complete"):
        next_one = store.next_league(league_id)
        rows.append(("next_season", "Next season", next_one["season_label"] if next_one else "Same people, names, crests and rules"))
    else:
        rows.append(("close", "Close league", "When the season is over"))
    return [(key, title, now, url_for(f"manage.{key}")) for key, title, now in rows]


def _invites_now():
    if _is("setup"):
        return f"{len(g.teams)} of {g.league['max_teams']} places taken"
    return "Let somebody in to look" if _is("complete") else "Hand a team to somebody new"


def _weeks_now(all_weeks):
    if _undecided():
        return "Needs you: a week has lost its matches"
    return f"{len(all_weeks)} weeks" if all_weeks else "None yet"


def _undecided():
    """The weeks that wait for a decision, see weeks.undecided(). Without a competition there are no matches to lose."""
    if _is("complete") or not store.competition_of(g.league["id"]):
        return []
    return weeks.undecided(g.league["id"], _now())


def _rules_now():
    league_rules = _rules()
    if not league_rules:
        return "None yet"
    return ", ".join([rule_words.value_words("season.format", league_rules["season"]["format"]),
                      rule_words.value_words("waivers.mode", league_rules["waivers"]["mode"]).lower()])


def _draft_now():
    real_draft = draft.real_draft(g.league["id"])
    return helpers.when(real_draft["scheduled_at"]) if real_draft and real_draft["scheduled_at"] else "Not set yet"


# ── A manager's own team ─────────────────────────────────────────────────────

COLOUR_WORDS = {"blue": "Blue", "clay": "Rust", "ochre": "Gold", "green": "Green", "teal": "Teal", "lilac": "Lilac",
                "violet": "Purple", "slate": "Slate"}


@bp.route("/your-team", methods=["GET", "POST"])
@manager_required
def own_team():
    """Its name and the colour of its crest. In a finished league it can only be read."""
    problems = {}
    if request.method == "POST":
        try:
            league_people.save_own_team(g.league["id"], g.team["id"], request.form.get("team_name", ""),
                                        request.form.get("colour", ""))
        except LeagueError as error:
            problems = error.problems
        else:
            flash("Saved.")
            return redirect(url_for("manage.own_team"))
    page = render_template("manage/own_team.html", problems=problems, form=request.form, colour_words=COLOUR_WORDS,
                           colours=helpers.free_colours(g.teams, g.team["id"]), longest=leagues.LONGEST_TEAM_NAME)
    return page, 400 if problems else 200


# ── What everybody can read ──────────────────────────────────────────────────

@bp.get("/rules")
def read_rules():
    today = _today()
    league_rules = _rules(today)
    people = store.members(g.league["id"])
    values = {"champion": _champion("Mid"), "rules": league_rules, "words": rule_words, "competition": store.competition_of(g.league["id"]),
              "runs_it": [one["display_name"] for one in people if one["role"] == "commissioner"],
              "last_change": next((line for line in _log() if line["action"] == "rules"), None)}
    if league_rules:
        # Until the setup is done we count the teams that are expected, and after that those that are there.
        values["groups"] = rule_words.page(league_rules, g.league["max_teams"] if _is("setup") else len(g.teams))
        values["example"] = rule_words.example(league_rules["scoring"])
        values["coming"] = [] if _is("complete") else leagues.coming_changes(g.league["id"], today)
        values["weeks"] = store.weeks(g.league["id"])
    return render_template("manage/read_rules.html", **values)


@bp.get("/history")
def history():
    lines = leagues.happened(g.league["id"])
    show_all = request.args.get("all") == "1"
    return render_template("manage/history.html", champion=_champion("Jungle"), lines=lines if show_all else lines[:SHORT_HISTORY], number=len(lines),
                           log=_log_with_draft(), champions=leagues.champions(g.league["id"]),
                           last_season=_if_member(g.league["previous_league_id"]),
                           next_season=_if_member((store.next_league(g.league["id"]) or {"id": None})["id"]))


def _if_member(league_id):
    """That other season of the same group, if this person may see it."""
    if league_id and users.membership(league_id, g.user["id"]):
        return users.league(league_id)
    return None


def _log():
    """The league log. A rule change is written with the names of the settings, so it gets its words here."""
    lines = []
    for row in store.log_lines(g.league["id"]):
        line = {**dict(row), "changes": [], "start": None}
        if row["action"] == "rules" and json.loads(row["detail"]):
            line["changes"] = rule_words.changes(json.loads(row["detail"]))
            start = re.match(r"Rules changed from (\d{4}-\d\d-\d\d)", row["message"])
            line["start"] = start[1] if start else None
        lines.append(line)
    return lines


def _log_with_draft():
    """The league log with the draft in it, the newest first."""
    lines = _log()
    drafted = store.drafted(g.league["id"])
    if drafted:
        lines.append({"who": "Draft", "at": draft.as_text(drafted["last_ms"]), "changes": [],
                      "message": f"{drafted['teams']} teams, {drafted['picks']} picks."})
    return sorted(lines, key=lambda line: line["at"], reverse=True)


# ── Admin: the first page ────────────────────────────────────────────────────

@bp.get("/manage/")
@commissioner_required
def index():
    checks = leagues.checklist(g.league["id"], _now()) if _is("setup") else []
    return _show("index", "index", checks=checks, ready=all(line["state"] != "todo" for line in checks),
                 people=store.members(g.league["id"]), waiting=_weeks_that_wait(), next_one=store.next_league(g.league["id"]))


def _weeks_that_wait():
    """Weeks that are over but not final, because something is missing. The others close by themselves in a moment."""
    if not _is("active"):
        return []
    today = _today()
    return [week for week in store.weeks(g.league["id"]) if not week["finalised_at"] and week["ends_on"] < today
            and weeks.missing(g.league["id"], week["week_no"])]


@bp.post("/manage/start")
@commissioner_required
def start():
    try:
        leagues.start_season(g.league["id"], g.user["id"])
    except (LeagueError, DraftError) as error:
        return _refused(error, "index")
    if _is("setup"):                                     # as it was before this click: not when the form was sent twice
        _tell_everyone("draft", "The setup is done. The draft can start.", "draft.room")
    return _done("Everything is set. The draft can start.", "index")


@bp.post("/manage/back-to-setup")
@commissioner_required
def back_to_setup():
    try:
        leagues.back_to_setup(g.league["id"], g.user["id"])
    except LeagueError as error:
        return _refused(error, "index")
    return _done("The setup is open again.", "index")


# ── Admin: people ────────────────────────────────────────────────────────────

@bp.get("/manage/members")
@commissioner_required
def members():
    return _show("members", "members", people=store.members(g.league["id"]))


@bp.route("/manage/members/<int:user_id>", methods=["GET", "POST"])
@also_when_finished
@commissioner_required
def member(user_id):
    person = next((one for one in store.members(g.league["id"]) if one["user_id"] == user_id), None)
    if person is None:
        abort(404)
    if request.method == "POST":
        try:
            league_people.set_role(g.league["id"], user_id, "commissioner" if request.form.get("runs_it") == "1" else "manager")
        except LeagueError as error:
            return _refused(error, "member", user_id=user_id)
        return _done("Saved.", "members" if user_id != g.user["id"] or request.form.get("runs_it") == "1" else "read_rules")
    return _show("member", "members", person=person)


@bp.post("/manage/members/<int:user_id>/remove")
@also_when_finished
@commissioner_required
def remove_member(user_id):
    person = users.get(user_id)
    if person is None or not users.membership(g.league["id"], user_id):
        abort(404)
    try:
        league_people.remove(g.league["id"], user_id)
    except LeagueError as error:
        return _refused(error, "member", user_id=user_id)
    if user_id == g.user["id"]:
        flash("You have left the league.")
        return redirect(url_for("leagues.index"))
    return _done(f"{person['display_name']} is out. If they had a team, it is still here for somebody else to take over.", "members")


@bp.route("/manage/teams", methods=["GET", "POST"])
@also_when_finished
@commissioner_required
def teams():
    people = store.members(g.league["id"])
    if request.method != "POST":
        return _show("teams", "teams", people=people, form={}, errors={}, longest=leagues.LONGEST_TEAM_NAME)
    names = {team["id"]: request.form.get(f"name-{team['id']}", team["name"]) for team in g.teams} if not _is("complete") else {}
    managers = {team["id"]: request.form.get(f"manager-{team['id']}", type=int) or None for team in g.teams
                if f"manager-{team['id']}" in request.form}
    try:
        league_people.save_teams(g.league["id"], names, managers)
    except LeagueError as error:
        return _show("teams", "teams", people=people, form=request.form, errors=error.problems,
                     longest=leagues.LONGEST_TEAM_NAME), 400
    return _done("Saved.", "teams")


@bp.post("/manage/teams/add")
@commissioner_required
def add_team():
    try:
        league_people.add_team(g.league["id"], request.form.get("team_name", ""))
    except LeagueError as error:
        return _refused(error, "teams")
    return _done("The team is in. Now choose who manages it, or send somebody its link.", "teams")


@bp.post("/manage/teams/<int:team_id>/delete")
@commissioner_required
def delete_team(team_id):
    if team_id not in [team["id"] for team in g.teams]:
        abort(404)
    try:
        league_people.delete_team(g.league["id"], team_id)
    except LeagueError as error:
        return _refused(error, "teams")
    return _done("The team is gone.", "teams")


# ── Admin: invites ───────────────────────────────────────────────────────────

@bp.get("/manage/invites")
@commissioner_required
def invites():
    managed = {one["fantasy_team_id"]: one["display_name"] for one in store.members(g.league["id"])}
    links = {invite["fantasy_team_id"]: invite for invite in reversed(store.open_invites(g.league["id"], _now()))}
    return _show("invites", "invites", links=links, managed=managed, places=range(len(g.teams), g.league["max_teams"]))


@bp.post("/manage/invites/new")
@also_when_finished
@commissioner_required
def new_invite():
    try:
        league_people.new_invite(g.league["id"], request.form.get("team_id", type=int), g.user["id"], _now())
    except LeagueError as error:
        return _refused(error, "invites")
    return _done("Here is the new link. The old one no longer works.", "invites")


# ── Admin: rules ─────────────────────────────────────────────────────────────

@bp.route("/manage/rules", methods=["GET", "POST"], endpoint="rules")
@commissioner_required
def edit_rules():
    now, today = _now(), _today()
    old_rules = _rules() or rules.make()
    if request.method != "POST":
        return _rules_form(old_rules, {}, today)
    new_rules = leagues.read_rules(request.form, old_rules)
    try:
        start = leagues.save_settings(g.league["id"], g.user["id"], request.form.get("name", g.league["name"]),
                                      request.form.get("teams", g.league["max_teams"]), new_rules, today, now)
    except (LeagueError, rules.RuleError) as error:
        return _rules_form(new_rules, error.problems, today), 400
    if _is("setup"):
        return _done("Saved.", "rules")
    if start is None:
        return _done("Saved. No rule has changed.", "rules")
    _tell_everyone("rules", f"The rules change on {helpers.day(start)}.", "manage.read_rules")
    return _done(f"Saved. The new rules start on {helpers.day(start)}. Points from before stay as they are.", "rules")


def _rules_form(form_rules, problems, today):
    competition = store.competition_of(g.league["id"])
    all_weeks = store.weeks(g.league["id"])
    fits = {}
    if competition:
        fits = leagues.facts(competition, store.match_days(competition["id"]), today)
    return _show("rules", "rules", rules=form_rules, words=rule_words, show_if=rules.SHOW_IF, weeks=all_weeks, fits=fits,
                 errors={name: rule_words.sentence(text) for name, text in problems.items()},
                 next_week=next((week for week in all_weeks if week["starts_on"] > today), None),
                 most_teams=leagues.MOST_TEAMS)


# ── Admin: weeks ─────────────────────────────────────────────────────────────

@bp.get("/manage/weeks", endpoint="weeks")
@commissioner_required
def show_weeks():
    now, today = _now(), _today()
    competition = store.competition_of(g.league["id"])
    changeable = weeks.can_get_new_days(g.league["id"], now) if competition and not _is("complete") else set()
    undecided = _undecided()
    waiting = {week["week_no"] for week in undecided}
    rows, before, is_locked = [], None, moves.locked_until(g.league["id"], now)
    for week in store.weeks(g.league["id"]):
        is_over = week["ends_on"] < today and not week["finalised_at"]
        state = weeks.state(week, now, today, week["first_start"])
        rows.append({**dict(week), "state": state, "word": weeks.word(state, is_locked),
                     "is_over": is_over, "missing": weeks.missing(g.league["id"], week["week_no"]) if is_over else [],
                     "hours_open": _hours_open(before, week),
                     "can_get_new_days": week["week_no"] in changeable - waiting})
        before = week
    return _show("weeks", "weeks", weeks=rows, competition=competition, undecided=undecided,
                 playoffs_are_set=matchups.playoffs_are_set(g.league["id"]),
                 can_test=leagues.can_have_test_weeks(g.league["id"]), has_fixtures=weeks.has_fixtures(g.league["id"]))


def _hours_open(before, week):
    """How long line-ups can be changed between two weeks. None if nobody knows yet."""
    closes = week["claims_at"] or week["locks_at"]
    if not before or not before["unlocks_at"] or not closes:
        return None
    return round((_moment(closes) - _moment(before["unlocks_at"])).total_seconds() / 3600)


def _moment(utc_text):
    return datetime.fromisoformat(utc_text.replace("Z", "+00:00"))


@bp.post("/manage/weeks/refresh")
@commissioner_required
def refresh_weeks():
    if not store.competition_of(g.league["id"]) or not store.rule_dates(g.league["id"]):
        return _refused("This league follows no competition yet", "weeks")
    try:
        number = leagues.make_weeks(g.league["id"], _now())
    except weeks.WeekError as error:
        return _refused(error, "weeks")
    if number and not weeks.has_fixtures(g.league["id"]):
        return _done("No fixtures are published yet, so the weeks stay as they are.", "weeks")
    return _done(f"The fixture list gives {number} week{'s' if number != 1 else ''}." if number
                 else "No fixtures are published yet. You can type the weeks yourself.", "weeks")


@bp.post("/manage/weeks/add")
@commissioner_required
def add_week():
    first, last = request.form.get("starts_on", ""), request.form.get("ends_on", "")
    label = " ".join(request.form.get("label", "").split())[:40]
    if not (_is_a_day(first) and _is_a_day(last)):
        return _refused("Give the first and the last day", "weeks")
    if first <= _today():
        return _refused("A new week has to start after today", "weeks")
    if not store.rule_dates(g.league["id"]):
        return _refused("Set the rules first", "weeks")
    try:
        leagues.add_week(g.league["id"], label, first, last, _now())
    except weeks.WeekError as error:
        return _refused(error, "weeks")
    return _done("The week is added.", "weeks")


@bp.post("/manage/weeks/test")
@commissioner_required
def add_test_weeks():
    try:
        number = leagues.add_test_weeks(g.league["id"], g.user["id"], _now())
    except leagues.LeagueError as error:
        return _refused(error, "weeks")
    return _done(f"{number} test weeks are added. You can start the draft now.", "weeks")


@bp.post("/manage/weeks/<int:week_no>/days")
@commissioner_required
def settle_week(week_no):
    """A week has lost its matches. do = "keep" or "move", and then starts_on and ends_on are its new days.
    seen_from = its first day on the page, because the number of a week can change."""
    form = request.form
    first, last = form.get("starts_on", ""), form.get("ends_on", "")
    if form.get("do") not in ("keep", "move"):
        return _refused("Choose what should happen to the week", "weeks")
    if form["do"] == "move" and not (_is_a_day(first) and _is_a_day(last)):
        return _refused("Give the first and the last of the new days", "weeks")
    if not store.competition_of(g.league["id"]) or not store.rule_dates(g.league["id"]):
        return _refused("This league follows no competition yet", "weeks")
    try:
        said = leagues.settle_week(g.league["id"], g.user["id"], week_no, form.get("seen_from", ""),
                                   (first, last) if form["do"] == "move" else None, _now())
    except weeks.WeekError as error:
        return _refused(error, "weeks")
    _tell_everyone("league", said, "manage.history")
    return _done(said, "weeks")


def _is_a_day(text):
    try:
        return datetime.strptime(text, "%Y-%m-%d").strftime("%Y-%m-%d") == text
    except ValueError:
        return False


@bp.post("/manage/weeks/<int:week_no>/close")
@commissioner_required
def close_week(week_no):
    try:
        weeks.close(g.league["id"], week_no, _now(), g.user["id"])
    except weeks.WeekError as error:
        return _refused(error, "weeks")
    return _done("The week is final. Points that arrive later still count.", "weeks")


# ── Admin: putting a team right ──────────────────────────────────────────────

ROSTER_PROBLEMS = {
    "not_on_roster": "They aren't in that team any more. Look again.",
    "no_slot": "There is no free place for that role. Take somebody out at the same time.",
    "not_available": "They can't be picked at the moment.",
    "already_owned": "Another team has them now. Look again.",
    "say_why": "Say why, so that everyone understands it later.",
}


NO_ROSTERS_NOW = "Teams can be corrected between the draft and the end of the season"


@bp.get("/manage/rosters", endpoint="rosters")
@commissioner_required
def choose_roster():
    if not _is("active"):
        return _refused(NO_ROSTERS_NOW, "index")
    return _show("rosters", "rosters", team=None, owned=store.owned(g.league["id"]))


@bp.route("/manage/rosters/<int:team_id>", methods=["GET", "POST"])
@commissioner_required
def correct_roster(team_id):
    team = next((one for one in g.teams if one["id"] == team_id), None)
    if team is None or not _rules():
        abort(404)
    if not _is("active"):                                # a player given out before the draft would block its last pick
        return _refused(NO_ROSTERS_NOW, "index")
    if request.method == "POST":
        problem = _correct(team)
        if not problem:
            return _done("Done. It is in the history, with your reason.", "rosters")
        flash(problem, "error")
    owned = store.owned(g.league["id"])
    page = _show("rosters", "rosters", team=team, owned=owned, slots=_rules(_today())["season"]["roster"],
                 free_players=store.free_players(g.league["id"]), free_teams=store.free_pro_teams(g.league["id"]),
                 counts_from=rosters.effective_day(g.league["id"], _now()), form=request.form)
    return page, 400 if request.method == "POST" else 200


def _correct(team):
    """Take one out, put one in, or both. If the one who comes belongs to another team, that team gets the one who goes.
    Returns a sentence if it did not work."""
    leaves, arrives = _read_item(request.form.get("out", "")), _read_item(request.form.get("in", ""))
    if not leaves and not arrives:
        return "Choose somebody to take out, somebody to put in, or both."
    why = request.form.get("why", "").strip()[:300]
    if not why:
        return ROSTER_PROBLEMS["say_why"]
    owned = store.owned(g.league["id"])
    owner = {_item(row): row["fantasy_team_id"] for row in owned}
    if arrives and owner.get(arrives) == team["id"]:
        return "They are in this team already."
    changes = {team["id"]: ([leaves] if leaves else [], [arrives] if arrives else [])}
    other = owner.get(arrives)
    if other:
        changes[other] = ([arrives], [leaves] if leaves else [])
    try:
        rosters.correct(g.league["id"], _rules(_today())["season"]["roster"], changes, g.user["id"],
                        f"{_what_changes(changes, owned)} {why}", _now())
    except rosters.MoveError as error:
        return ROSTER_PROBLEMS.get(str(error), "That didn't work. Nothing was changed.")
    people = [one["user_id"] for one in store.members(g.league["id"]) if one["fantasy_team_id"] in changes]
    notify.send(people, g.league["id"], "roster", "Your team was corrected. The history says why.", url_for("manage.history"))
    return None


def _what_changes(changes, owned):
    """For the history: "Smite Club gives up Faker and gets Chovy." for every team that changes."""
    free = [*store.free_players(g.league["id"]), *store.free_pro_teams(g.league["id"])]
    names = {_item(row): row["name"] for row in [*map(dict, free), *map(dict, owned)]}
    sentences = []
    for team in g.teams:
        leaving, arriving = changes.get(team["id"], ([], []))
        parts = [f"{verb} {names.get(item, 'somebody')}" for verb, items in (("gives up", leaving), ("gets", arriving)) for item in items]
        if parts:
            sentences.append(f"{team['name']} {' and '.join(parts)}.")
    return " ".join(sentences)


def _item(row):
    return ("player", row["player_id"]) if dict(row).get("player_id") else ("team", row["pro_team_id"])


def _read_item(text):
    """"player:7" -> ("player", 7). None if nobody was chosen."""
    found = re.fullmatch(r"(player|team):(\d{1,9})", text)
    return (found[1], int(found[2])) if found else None


# ── Admin: the draft date ────────────────────────────────────────────────────

@bp.route("/manage/date", methods=["GET", "POST"], endpoint="draft")
@commissioner_required
def draft_date():
    if not _is("setup", "drafting"):
        return _refused("The draft is over", "index")
    real_draft = draft.real_draft(g.league["id"])
    if request.method == "POST":
        try:
            moment = leagues.read_moment(request.form.get("draft_day", ""), request.form.get("draft_time", ""),
                                         g.user["time_zone"], _now())
            draft.schedule(g.league["id"], moment, g.user["id"])
        except LeagueError as error:
            return _refused(error, "draft")
        except DraftError:
            return _refused("The draft has already started", "draft")
        before = real_draft["scheduled_at"] if real_draft else None
        if moment and moment != before:
            _tell_the_date(g.league["id"], moment)
        elif before and not moment:
            _tell_everyone("draft", "The draft has no date for now.", "draft.room")
        return _done("Saved. Everyone sees it in their own time." if moment else "Saved. There is no date for now.", "draft")
    at = real_draft["scheduled_at"] if real_draft else None
    return _show("draft", "draft", at=at, local=_local(at))


def _local(utc_text):
    """("2027-04-03", "19:00") for the two fields, in the time zone of the person who is looking."""
    if not utc_text:
        return "", ""
    moment = _moment(utc_text).astimezone(ZoneInfo(g.user["time_zone"]))
    return moment.strftime("%Y-%m-%d"), moment.strftime("%H:%M")


# ── Admin: the end, and the next beginning ───────────────────────────────────

@bp.route("/manage/close", methods=["GET", "POST"])
@commissioner_required
def close():
    if request.method == "POST":
        if request.form.get("sure") != "1":
            return _refused("Tick the box first", "close")
        try:
            leagues.close(g.league["id"], g.user["id"], request.form.get("champion", type=int), _now())
        except LeagueError as error:
            return _refused(error, "close")
        _tell_everyone("league", f"{g.league['name']} is over for this season.", "manage.history")
        return _done("The season is over. Nothing in it can change any more.", "index")
    if _is("complete"):
        return redirect(url_for("manage.index"))
    choices = [("", "Nobody")] + [(team["id"], team["name"]) for team in g.teams]
    return _show("close", "close", choices=choices, unfinished=leagues.unfinished(g.league["id"]), likely=leagues.likely_champion(g.league["id"]))


@bp.route("/manage/next", methods=["GET", "POST"])
@also_when_finished
@commissioner_required
def next_season():
    now = _now()
    already = store.next_league(g.league["id"])
    if already and users.membership(already["id"], g.user["id"]) and request.method != "POST":
        return redirect(url_for("manage.index", league_id=already["id"]))
    if not _is("complete"):
        return _refused("Close this season first", "close")
    problems = {}
    if request.method == "POST":
        try:
            moment = leagues.read_moment(request.form.get("draft_day", ""), request.form.get("draft_time", ""), g.user["time_zone"], now)
            new_id = leagues.next_season(g.league["id"], g.user["id"], request.form.get("competition_id", type=int), moment, now)
        except LeagueError as error:
            problems = error.problems
        else:
            if not already:                              # not when the form was sent twice
                _tell_about_next_season(new_id, moment)
            flash("The next season is ready. Have a look at the list below.")
            return redirect(url_for("manage.index", league_id=new_id))
    page = _show("next", "next_season", competitions=leagues.offered(now[:10]), errors=problems, form=request.form,
                 people=leagues.who_comes_along(g.league["id"]))
    return page, 400 if problems else 200
