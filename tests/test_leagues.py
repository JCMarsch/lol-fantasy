"""Making a league, joining it, getting it ready, closing it and starting the next season (services/leagues.py,
services/league_people.py and services/rule_words.py). The pages are tested in tests/test_manage.py."""

import re
import sqlite3
from datetime import date, timedelta

import pytest

import helpers
from database import connection as db
from database import leagues as store
from database import users
from services import draft, league_people, leagues, rosters, rule_words, rules, team_crests, weeks
from services.leagues import LeagueError
from tests.helpers import NOW as APRIL
from tests.season_2027 import FINISHED, NOW, RUNNING
from tests.website import add_person, everything_in

FRIDAY = NOW["friday"]
SUMMER = 3                                               # a competition that isn't the LCK
KICK_OFF = "2027-07-10T18:00:00Z"


@pytest.fixture
def summer(season):
    """The realistic site, and a European split with 10 teams, 50 players and matches of every length."""
    db.query("""INSERT INTO competitions (id, code, year, split, name, region, time_zone)
                VALUES (3, 'LEC', 2027, 'Summer', 'LEC 2027 Summer', 'Europe', 'Europe/Berlin')""")
    db.query("INSERT INTO competition_teams (competition_id, pro_team_id) SELECT 3, pro_team_id FROM competition_teams WHERE competition_id = 2")
    db.query("""INSERT INTO competition_players (competition_id, player_id, pro_team_id, role)
                SELECT 3, player_id, pro_team_id, role FROM competition_players WHERE competition_id = 2""")
    for week in range(5):
        for number, best_of in enumerate((1, 3, 5)):
            day = str(date(2027, 7, 17) + timedelta(days=7 * week + number // 2))
            db.query("""INSERT INTO pro_series (competition_id, team_a_id, team_b_id, starts_at, match_date, best_of)
                        VALUES (3, ?, ?, ?, ?, ?)""", (number + 1, number + 4, f"{day}T1{5 + number}:00:00Z", day, best_of))


def make(teams=4, competition_id=SUMMER, user_id=2, draft_at=None, team_name="Baron Nashville", now=FRIDAY, **changes):
    changes.setdefault("playoffs", {"teams": min(4, teams)})
    return leagues.create(user_id, "Nexus  Nights ", team_name, competition_id, teams, rules.make(**changes), draft_at, now)


def fill_up(league_id, number, first=3):
    """Users 3, 4, 5, ... join with the link."""
    token = league_people.invite_link(league_id, None, 2, FRIDAY)
    for user_id in range(first, first + number):
        league_people.join(token, user_id, f"Team {user_id}", FRIDAY)


def problems_of(function, *args, **options):
    with pytest.raises((LeagueError, rules.RuleError)) as caught:
        function(*args, **options)
    return caught.value.problems


# ── Making a league ──────────────────────────────────────────────────────────

def test_a_new_league_has_everything(summer):
    league_id = make(draft_at=KICK_OFF)
    league, member = users.league(league_id), users.membership(league_id, 2)
    assert (league["name"], league["season_label"], league["status"], league["max_teams"]) == ("Nexus Nights", "LEC 2027 Summer", "setup", 4)
    assert member["role"] == "commissioner" and users.teams_in(league_id)[0]["id"] == member["fantasy_team_id"]
    assert rules.for_day(league_id, "2027-07-17")["scoring"]["kill"] == 3
    assert draft.real_draft(league_id)["scheduled_at"] == KICK_OFF
    # Three weeks for the table and one for each of the two rounds of the playoffs.
    assert [(week["label"], week["kind"]) for week in store.weeks(league_id)] == [
        ("Week 1", "regular"), ("Week 2", "regular"), ("Week 3", "regular"), ("Week 4", "playoff"), ("Week 5", "playoff")]


def test_somebody_can_run_a_league_without_playing(summer):
    league_id = make(team_name=" ")
    assert users.teams_in(league_id) == [] and users.membership(league_id, 2)["fantasy_team_id"] is None


def test_a_league_can_be_made_before_anything_is_known_about_its_competition(season):
    db.query("""INSERT INTO competitions (id, code, year, split, name, region, kind, time_zone)
                VALUES (4, 'MSI', 2027, 'Main', 'MSI 2027', 'International', 'international', 'Asia/Seoul')""")
    offer = next(one for one in leagues.offered("2027-05-14") if one["id"] == 4)
    assert (offer["dates"], offer["teams"], offer["weeks"]) == ("Dates not announced yet", 0, 0)
    league_id = make(competition_id=4)
    assert store.weeks(league_id) == []
    lines = {line["title"]: line["state"] for line in leagues.checklist(league_id, FRIDAY)}
    assert lines["Weeks"] == "todo"


def test_a_league_made_in_the_middle_of_a_split_starts_with_the_next_week(season):
    league_id = make(competition_id=2)
    first = store.weeks(league_id)[0]
    assert (first["week_no"], first["label"], first["starts_on"]) == (1, "Week 1", "2027-05-17")
    leagues.make_weeks(league_id, FRIDAY)                # and it stays like that when the fixtures are looked at again
    assert [week["label"] for week in store.weeks(league_id)] == ["Week 1", "Week 2", "Week 3"]


def test_everything_that_is_wrong_is_said_at_once(summer):
    found = problems_of(leagues.create, 2, "", "x" * 31, 99, "many", rules.make(), None, FRIDAY)
    assert set(found) == {"name", "team_name", "competition_id", "teams"}
    assert "playoffs.teams" in problems_of(make, 3, playoffs={"teams": 4})
    assert "trades.veto_votes" in problems_of(make, 3, trades={"veto_votes": 2})
    assert "season.roster" in problems_of(make, 9)       # nine flex players on top of 45, out of 50
    assert make(9, season={"roster": rules.SHAPES["Any four players"]})


def test_a_competition_that_is_over_or_closed_is_not_offered(summer):
    assert [one["id"] for one in leagues.offered("2027-05-14")] == [2, SUMMER]
    assert [one["id"] for one in leagues.offered("2027-07-01")] == [SUMMER]
    db.query("UPDATE competitions SET is_open = 0 WHERE id = 3")
    assert leagues.offered("2027-07-01") == []


def test_a_power_cut_while_making_a_league_leaves_nothing(summer, monkeypatch):
    before = db.one("SELECT COUNT(*) FROM leagues")[0]

    def power_cut(*_):
        raise RuntimeError("power cut")
    monkeypatch.setattr(draft, "schedule", power_cut)
    with pytest.raises(RuntimeError):
        make(draft_at=KICK_OFF)
    assert db.one("SELECT COUNT(*) FROM leagues")[0] == before
    assert db.one("SELECT COUNT(*) FROM league_members WHERE user_id = 2")[0] == 2


@pytest.mark.parametrize("day, time, zone, moment", [
    ("2027-07-10", "19:00", "Europe/London", "2027-07-10T18:00:00Z"), ("2027-12-10", "", "Europe/London", "2027-12-10T19:00:00Z"),
    ("2027-07-10", "19:00", "Asia/Seoul", "2027-07-10T10:00:00Z"), ("", "19:00", "Europe/London", None)])
def test_the_draft_date_is_read_in_your_own_time(day, time, zone, moment):
    assert leagues.read_moment(day, time, zone, FRIDAY) == moment


@pytest.mark.parametrize("day, time", [("2027-05-14", "18:30"), ("10.7.2027", "19:00"), ("2027-07-10", "late")])
def test_a_draft_date_that_makes_no_sense(day, time):
    assert "draft_day" in problems_of(leagues.read_moment, day, time, "Europe/London", FRIDAY)


# ── From the first link to the first pick ────────────────────────────────────

@pytest.mark.parametrize("teams", [2, 3, 5, 8])
def test_every_size_gets_to_its_draft_and_through_it(summer, set_clock, teams):
    set_clock(2027, 7, 10, 18)
    league_id = make(teams, season={"roster": rules.SHAPES["Any three players"]}, trades={"veto_votes": 0})
    fill_up(league_id, teams - 1)
    draft_id = leagues.start_season(league_id, 2)
    draft.kick_off(league_id, draft_id, {})
    while draft.real_draft(league_id)["status"] == "running":
        turn = draft.real_draft(league_id)["turn_no"]
        team_id = db.one("SELECT team_id FROM draft_turns WHERE league_id = ? AND draft_id = ? AND turn_no = ?", (league_id, draft_id, turn))[0]
        free = next(row for row in store.free_players(league_id) if not db.one(
            "SELECT 1 FROM draft_selections WHERE league_id = ? AND player_id = ?", (league_id, row["player_id"])))
        draft.pick(league_id, draft_id, turn, team_id, ("player", free["player_id"]), f"token {turn}")
    assert users.league(league_id)["status"] == "active" and len(store.owned(league_id)) == 3 * teams


def test_the_setup_waits_for_what_is_missing(summer, set_clock):
    set_clock(2027, 5, 14, 17, 40)
    league_id = make(teams=6)
    assert "invites" in problems_of(leagues.start_season, league_id, 2)
    fill_up(league_id, 1)
    assert "Only 2 teams" in problems_of(leagues.start_season, league_id, 2)["rules"]            # four places in the playoffs
    fill_up(league_id, 2, first=4)
    assert leagues.start_season(league_id, 2)            # four of six are enough


def test_done_with_the_setup_twice_and_back_again(summer, set_clock):
    set_clock(2027, 5, 14, 17, 40)
    league_id = make()
    fill_up(league_id, 3)
    token = league_people.invite_link(league_id, None, 2, FRIDAY)
    assert leagues.start_season(league_id, 2) == leagues.start_season(league_id, 2)
    assert users.league(league_id)["status"] == "drafting"
    assert league_people.look_at(token, 91, FRIDAY)["does"] == "gone"
    assert db.one("SELECT COUNT(*) FROM league_log WHERE league_id = ?", (league_id,))[0] == 1

    leagues.back_to_setup(league_id, 2)
    assert users.league(league_id)["status"] == "setup"
    draft.kick_off(league_id, leagues.start_season(league_id, 2), {})
    assert "draft has started" in problems_of(leagues.back_to_setup, league_id, 2)["league"]
    assert "already started" in problems_of(leagues.start_season, RUNNING, 2)["league"]


# ── Trying things out before the fixtures are published ──────────────────────

@pytest.fixture
def unpublished(summer):
    """The same competition, before anybody knows its matches. Returns a function that publishes them."""
    matches = [tuple(row) for row in db.query("SELECT team_a_id, team_b_id, starts_at, match_date, best_of FROM pro_series WHERE competition_id = 3")]
    db.query("DELETE FROM pro_series WHERE competition_id = 3")

    def publish():
        for match in matches:
            db.query("INSERT INTO pro_series (competition_id, team_a_id, team_b_id, starts_at, match_date, best_of) VALUES (3, ?, ?, ?, ?, ?)", match)
    return publish


def test_test_weeks_let_the_draft_start(unpublished):
    league_id = make()
    fill_up(league_id, 3)
    assert "no weeks to play yet" in problems_of(leagues.start_season, league_id, 2)["weeks"]
    assert leagues.can_have_test_weeks(league_id)
    assert leagues.add_test_weeks(league_id, 2, FRIDAY) == 5
    all_weeks = store.weeks(league_id)
    # Friday is 14 May. Everybody meets everybody in three weeks, and two are for the playoffs.
    assert [(week["starts_on"], week["ends_on"], week["kind"]) for week in all_weeks][:4:3] == [
        ("2027-05-17", "2027-05-23", "regular"), ("2027-06-07", "2027-06-13", "playoff")]
    assert not leagues.can_have_test_weeks(league_id)
    assert "weeks" in problems_of(leagues.add_test_weeks, league_id, 2, FRIDAY)
    assert leagues.start_season(league_id, 2)


def test_test_weeks_stay_until_there_are_fixtures(unpublished):
    """The job looks at the fixtures every day. An empty list used to mean that every week had lost its matches."""
    league_id = make()
    fill_up(league_id, 3)
    leagues.add_test_weeks(league_id, 2, FRIDAY)
    before = [tuple(week) for week in store.weeks(league_id)]
    assert leagues.make_weeks(league_id, FRIDAY) == 5 and [tuple(week) for week in store.weeks(league_id)] == before

    db.query("UPDATE leagues SET status = 'active' WHERE id = ?", (league_id,))
    leagues.fill_weeks(league_id)
    assert store.has_matchups(league_id)
    assert leagues.make_weeks(league_id, FRIDAY) == 5 and weeks.undecided(league_id, FRIDAY) == []


@pytest.mark.parametrize("begun", [False, True])
def test_the_real_fixtures_take_the_place_of_test_weeks(unpublished, set_clock, begun):
    set_clock(2027, 5, 26 if begun else 14, 17, 40)      # one test week is over by then, and the next has begun
    now = "2027-05-26T17:40:00Z" if begun else FRIDAY
    league_id = make()
    fill_up(league_id, 3)
    leagues.add_test_weeks(league_id, 2, FRIDAY)
    unpublished()
    leagues.make_weeks(league_id, now)
    leagues.start_season(league_id, 2)
    real = [week["starts_on"] for week in store.weeks(league_id) if week["first_start"]]
    assert real == ["2027-07-12", "2027-07-19", "2027-07-26", "2027-08-02", "2027-08-09"]
    if not begun:
        assert len(store.weeks(league_id)) == 5


def test_a_league_with_fixtures_gets_no_test_weeks(summer):
    league_id = make()
    db.query("DELETE FROM fantasy_weeks WHERE league_id = ?", (league_id,))
    assert not leagues.can_have_test_weeks(league_id)
    assert "weeks" in problems_of(leagues.add_test_weeks, league_id, 2, FRIDAY)


def test_weeks_that_begin_before_the_draft_are_left_out(summer, set_clock):
    set_clock(2027, 7, 20, 12)                           # the first weekend has been played by now
    league_id = make(playoffs={"teams": 2}, now=FRIDAY)
    fill_up(league_id, 3)
    leagues.start_season(league_id, 2)
    all_weeks = store.weeks(league_id)
    assert [week["week_no"] for week in all_weeks] == [1, 2, 3, 4] and all_weeks[0]["starts_on"] == "2027-07-19"
    assert [week["kind"] for week in all_weeks] == ["regular"] * 3 + ["playoff"]


def test_a_season_that_is_too_short_for_its_playoffs(season, set_clock):
    set_clock(2027, 5, 24, 12)                           # two weeks are left, and eight teams need three rounds
    league_id = make(8, competition_id=2, playoffs={"teams": 8}, now="2027-05-24T12:00:00Z")
    fill_up(league_id, 7)
    assert "season has only" in " ".join(line["say"] for line in leagues.checklist(league_id, "2027-05-24T12:00:00Z") if line["state"] == "todo")


@pytest.mark.parametrize("places, rounds", [(0, 0), (2, 1), (3, 2), (4, 2), (5, 3), (8, 3)])
def test_rounds_of_the_playoffs(places, rounds):
    assert leagues.playoff_rounds(places) == rounds


# ── Invites and joining ──────────────────────────────────────────────────────

def test_joining(summer):
    league_id = make(teams=2)
    token = league_people.invite_link(league_id, None, 2, FRIDAY)
    assert league_people.look_at(token, 91, FRIDAY)["does"] == "new team"
    assert "already has that name" in problems_of(league_people.join, token, 91, "baron nashville", FRIDAY)["team_name"]
    assert "team_name" in problems_of(league_people.join, token, 91, "", FRIDAY)
    assert users.membership(league_id, 91) is None       # nothing is left of a try that went wrong

    assert league_people.join(token, 91, "Smite Club", FRIDAY) == league_id
    assert league_people.join(token, 91, "Another", FRIDAY) == league_id                         # a second tap
    assert [team["name"] for team in users.teams_in(league_id)] == ["Baron Nashville", "Smite Club"]
    assert league_people.look_at(token, 92, FRIDAY)["does"] == "full"
    assert problems_of(league_people.join, token, 92, "Late", FRIDAY)
    assert users.membership(league_id, 92) is None


def test_a_link_ends(summer):
    league_id = make()
    token = league_people.invite_link(league_id, None, 2, FRIDAY)
    assert league_people.invite_link(league_id, None, 2, FRIDAY) == token
    assert league_people.look_at(token, 91, "2027-06-20T00:00:00Z")["does"] == "gone"
    newer = league_people.new_invite(league_id, None, 2, FRIDAY)
    assert league_people.look_at(token, 91, FRIDAY)["does"] == "gone" and league_people.look_at(newer, 91, FRIDAY)["league"]
    assert league_people.look_at("no-such-link", 91, FRIDAY)["league"] is None


def test_a_link_to_a_running_league_does_not_say_which_one(season):
    db.query("INSERT INTO league_invites VALUES ('a-link-from-before-the-draft', 2, NULL, 2, '2099-01-01T00:00:00Z', 5)")
    assert league_people.look_at("a-link-from-before-the-draft", 91, FRIDAY) == {"does": "started", "league": None, "team": None}
    assert problems_of(league_people.join, "a-link-from-before-the-draft", 91, "Late", FRIDAY)
    assert "team" in problems_of(league_people.new_invite, RUNNING, None, 2, FRIDAY)


def test_taking_over_a_team(season):
    league_people.remove(RUNNING, 4)
    token = league_people.new_invite(RUNNING, 202, 2, FRIDAY)
    assert league_people.look_at(token, 91, FRIDAY)["team"]["name"] == "Gank Me Later"
    league_people.join(token, 91, "", FRIDAY)
    assert users.membership(RUNNING, 91)["fantasy_team_id"] == 202
    assert league_people.look_at(token, 92, FRIDAY)["does"] == "gone"
    # Somebody else has the team by now, so another link for it is no good either.
    assert league_people.look_at(league_people.new_invite(RUNNING, 202, 2, FRIDAY), 92, FRIDAY)["does"] == "gone"
    assert "team" in problems_of(league_people.new_invite, RUNNING, 101, 2, FRIDAY)              # a team of league 1


def test_the_watcher_gets_a_team(season):
    """Somebody who is in the league already, but had no team."""
    league_people.remove(RUNNING, 4)
    league_people.join(league_people.new_invite(RUNNING, 202, 2, FRIDAY), 90, "", FRIDAY)
    assert users.membership(RUNNING, 90)["fantasy_team_id"] == 202


def test_looking_at_a_finished_league(season):
    token = league_people.new_invite(FINISHED, None, 2, FRIDAY)
    league_people.join(token, 91, "", FRIDAY)
    assert users.membership(FINISHED, 91)["fantasy_team_id"] is None and len(users.teams_in(FINISHED)) == 8


# ── People and teams ─────────────────────────────────────────────────────────

def test_two_people_swap_teams_and_two_teams_swap_names(season):
    before = everything_in(FINISHED)
    names = {200: "Faker It Till You Make It", 201: "Baron Nashor's Accountants"}
    league_people.save_teams(RUNNING, names, {200: 3, 201: 2, 202: None})
    assert users.membership(RUNNING, 2)["fantasy_team_id"] == 201 and users.membership(RUNNING, 3)["fantasy_team_id"] == 200
    assert users.membership(RUNNING, 4)["fantasy_team_id"] is None and users.membership(RUNNING, 5)["fantasy_team_id"] == 203
    assert {team["id"]: team["name"] for team in users.teams_in(RUNNING)}[200] == names[200]
    assert everything_in(FINISHED) == before


@pytest.mark.parametrize("names, managers, field", [
    ({}, {200: 2, 201: 2}, "teams"), ({}, {200: 91}, "teams"), ({}, {100: 2}, "teams"), ({100: "Mine now"}, {}, "teams"),
    ({200: "smite club"}, {}, "name-200"), ({200: ""}, {}, "name-200"), ({200: "x" * 31}, {}, "name-200")])
def test_teams_that_can_not_be_saved(season, names, managers, field):
    before = everything_in(RUNNING), everything_in(FINISHED)
    assert field in problems_of(league_people.save_teams, RUNNING, names, managers)
    assert (everything_in(RUNNING), everything_in(FINISHED)) == before


def test_a_power_cut_while_teams_change_hands(season, monkeypatch):
    before, real, calls = everything_in(RUNNING), store.set_team_of, []

    def power_cut(*args):
        calls.append(args)
        if len(calls) == 3:
            raise RuntimeError("power cut")
        real(*args)
    monkeypatch.setattr(store, "set_team_of", power_cut)
    with pytest.raises(RuntimeError):
        league_people.save_teams(RUNNING, {}, {200: 3, 201: 2})
    assert everything_in(RUNNING) == before


def test_somebody_always_runs_the_league(season):
    assert "role" in problems_of(league_people.set_role, RUNNING, 2, "manager")
    assert "role" in problems_of(league_people.remove, RUNNING, 2)
    league_people.set_role(RUNNING, 3, "commissioner")
    league_people.remove(RUNNING, 2)
    assert users.membership(RUNNING, 2) is None and "role" in problems_of(league_people.set_role, RUNNING, 3, "manager")
    assert "user" in problems_of(league_people.set_role, RUNNING, 92, "commissioner")


def test_a_team_leaves_before_the_draft(summer):
    league_id = make()
    fill_up(league_id, 3)
    draft_id = draft.open_lobby(league_id)
    second, third = users.teams_in(league_id)[1]["id"], users.teams_in(league_id)[2]["id"]
    draft.set_queue(league_id, draft_id, second, [("player", 12)], [])
    league_people.delete_team(league_id, second)
    assert [(seat["seat"], seat["team_id"]) for seat in draft.get_seats(league_id, draft_id)][1] == (2, third)
    assert users.membership(league_id, 3)["fantasy_team_id"] is None and len(users.teams_in(league_id)) == 3
    assert "team" in problems_of(league_people.delete_team, RUNNING, 200)
    assert "team" in problems_of(league_people.delete_team, league_id, 200)                      # another league's team
    assert "team_name" in problems_of(league_people.add_team, RUNNING, "Late")


# ── The settings ─────────────────────────────────────────────────────────────

def test_changing_the_setup(summer):
    league_id = make()
    fill_up(league_id, 2)
    new_rules = rules.make(playoffs={"teams": 2}, scoring={"kill": 4})
    leagues.save_settings(league_id, 2, "Other name", "6", new_rules, "2027-05-14", FRIDAY)
    assert (users.league(league_id)["name"], users.league(league_id)["max_teams"]) == ("Other name", 6)
    assert rules.for_day(league_id, "2027-07-20")["scoring"]["kill"] == 4
    assert [week["kind"] for week in store.weeks(league_id)] == ["regular"] * 4 + ["playoff"]
    assert "3 teams" in problems_of(leagues.save_settings, league_id, 2, "x", "2", new_rules, "2027-05-14", FRIDAY)["teams"]
    assert "playoffs.teams" in problems_of(leagues.save_settings, league_id, 2, "x", "3", rules.make(), "2027-05-14", FRIDAY)
    assert users.league(league_id)["name"] == "Other name"


def test_a_change_in_the_season_gets_words(season):
    new_rules = rules.for_day(RUNNING, "2027-05-14")
    new_rules["scoring"]["kill"], new_rules["playoffs"]["teams"], new_rules["trades"]["veto"] = 4, 0, "none"
    assert leagues.save_settings(RUNNING, 2, "The Rift Regulars", None, new_rules, "2027-05-15", FRIDAY) == "2027-05-17"
    assert leagues.coming_changes(RUNNING, "2027-05-15") == [("2027-05-17", [
        "Kill: 3 to 4", "Who can stop a trade: The other managers to nobody", "Teams in the playoffs: 4 to none"])]
    assert leagues.coming_changes(RUNNING, "2027-05-17") == []
    # The last two weeks were for the playoffs. Now they are normal weeks, and everybody plays in them.
    assert [week["kind"] for week in store.weeks(RUNNING)][-2:] == ["regular"] * 2
    last_weeks = [week["week_no"] for week in store.weeks(RUNNING)][-2:]
    for week_no in last_weeks:
        drawn = db.query("SELECT * FROM matchups WHERE league_id = ? AND week_no = ?", (RUNNING, week_no))
        assert len(drawn) == 4 and all(one["kind"] == "regular" and one["away_team_id"] for one in drawn)


# ── The end of a season and the next one ─────────────────────────────────────

def close_it(league_id=RUNNING, champion=201):
    leagues.close(league_id, 2, champion, FRIDAY)


def test_closing_a_league(season):
    assert "4 weeks" in leagues.unfinished(RUNNING)[0] and leagues.unfinished(FINISHED) == []
    with pytest.raises(LeagueError):
        close_it(champion=100)                           # a team of last season
    close_it()
    close_it()                                           # a second tap
    league = users.league(RUNNING)
    assert league["status"] == "complete" and league["champion_team_id"] == 201
    assert db.one("SELECT COUNT(*) FROM trades WHERE league_id = 2 AND status IN ('offered', 'accepted')")[0] == 0
    assert db.one("SELECT COUNT(*) FROM roster_moves WHERE league_id = 2 AND status IN ('queued', 'waiting')")[0] == 0
    assert [one["team_name"] for one in leagues.champions(RUNNING)] == ["Faker It Till You Make It", "Gank Me Later"]
    with pytest.raises(sqlite3.IntegrityError):
        db.query("UPDATE fantasy_teams SET name = 'x' WHERE league_id = 2 AND id = 200")
    assert db.query("PRAGMA foreign_key_check") == []


def test_closing_waits_for_points_and_for_the_draft(season, set_clock):
    db.query("INSERT INTO scores_due (league_id, match_date, added_at) VALUES (2, '2027-05-14', ?)", (FRIDAY,))
    assert "worked out" in problems_of(close_it)["league"]
    assert users.league(RUNNING)["status"] == "active"


def test_who_probably_won(season):
    db.query("UPDATE leagues SET status = 'active', completed_at = NULL, champion_team_id = NULL WHERE id = 1")
    assert leagues.likely_champion(FINISHED) == store.winner_of_the_final(FINISHED) == 102
    assert leagues.likely_champion(RUNNING) is None      # its final has not been played


def test_the_next_season(summer):
    close_it()
    before = everything_in(RUNNING)
    new_id = leagues.next_season(RUNNING, 2, SUMMER, KICK_OFF, FRIDAY)
    assert leagues.next_season(RUNNING, 2, SUMMER, KICK_OFF, FRIDAY) == new_id                   # a second tap
    assert everything_in(RUNNING) == before

    new = users.league(new_id)
    assert (new["name"], new["season_label"], new["status"], new["previous_league_id"]) == ("The Rift Regulars", "LEC 2027 Summer", "setup", RUNNING)
    old_teams, new_teams = users.teams_in(RUNNING), users.teams_in(new_id)
    assert [team["name"] for team in new_teams] == [team["name"] for team in old_teams]          # the same order means the same crests
    places = lambda league_id: {one["user_id"]: (one["role"], one["team_name"]) for one in store.members(league_id)}
    assert places(new_id) == places(RUNNING)
    old_rules, new_rules = rules.for_day(RUNNING, "9999-12-31"), rules.for_day(new_id, "9999-12-31")
    assert new_rules["trades"].pop("deadline_week") == 0 and old_rules["trades"].pop("deadline_week") == 7
    assert new_rules == old_rules
    assert len(store.weeks(new_id)) == 5 and draft.real_draft(new_id)["scheduled_at"] == KICK_OFF
    assert db.query("PRAGMA foreign_key_check") == []


def test_the_crests_come_along_into_the_next_season(summer):
    recipe = {"frame": "ring", "sign": "wolf", "letters": "", "colours": ["gold", "navy", "white"]}
    team_crests.save_recipe(RUNNING, 203, recipe, FRIDAY)
    db.query("INSERT INTO team_crests (league_id, fantasy_team_id, picture, file_name) VALUES (?, 201, x'89', 'a.png')", (RUNNING,))
    close_it()
    new_id = leagues.next_season(RUNNING, 2, SUMMER, KICK_OFF, FRIDAY)
    old = [(team["name"], team["crest_recipe"], team["crest_picture"]) for team in users.teams_in(RUNNING)]
    assert [(team["name"], team["crest_recipe"], team["crest_picture"]) for team in users.teams_in(new_id)] == old
    assert len([one for one in old if one[1] or one[2]]) == 2
    new_team = users.teams_in(new_id)[1]
    assert team_crests.picture(new_id, new_team["id"], "a.png") == (b"\x89", "image/png")


def test_a_power_cut_while_the_next_season_is_made(summer, monkeypatch):
    close_it()

    def power_cut(*_):
        raise RuntimeError("power cut")
    monkeypatch.setattr(store, "add_first_rules", power_cut)
    with pytest.raises(RuntimeError):
        leagues.next_season(RUNNING, 2, SUMMER, None, FRIDAY)
    assert store.next_league(RUNNING) is None and db.one("SELECT COUNT(*) FROM fantasy_teams WHERE league_id > 3")[0] == 0


def test_the_next_season_needs_a_closed_one(summer):
    assert "Close" in problems_of(leagues.next_season, RUNNING, 2, SUMMER, None, FRIDAY)["league"]
    close_it()
    assert "competition_id" in problems_of(leagues.next_season, RUNNING, 2, 1, None, FRIDAY)     # over since 2026


def test_2026_can_be_followed_by_a_new_season(site):
    """Its rules are recorded as they were, even where the form would not allow that number today."""
    db.query("UPDATE competitions SET starts_on = '2027-04-05' WHERE id = 2")
    add_person(2, "alex")
    new_id = leagues.next_season(1, 2, 2, None, APRIL)
    assert len(users.teams_in(new_id)) == len(users.teams_in(1)) and rules.check(rules.for_day(new_id, "9999-12-31"))


def test_a_number_the_form_does_not_allow_goes_back_to_the_usual_one(season):
    db.query("UPDATE league_rules SET rules_json = json_set(rules_json, '$.scoring.kill', 99, '$.scoring.old', 1) WHERE league_id = 2")
    assert leagues.carried_rules(RUNNING)["scoring"]["kill"] == 3


# ── Words ────────────────────────────────────────────────────────────────────

def every_setting():
    return {f"{group}.{key}": (kind, allowed) for group, key, kind, _, allowed, _ in rules.FIELDS if f"{group}.{key}" not in rules.NOT_YET}


def test_every_setting_has_its_words():
    settings = every_setting()
    assert set(rule_words.QUESTIONS) == set(settings)
    for name, (kind, allowed) in settings.items():
        if kind == "choice" and name != "playoffs.teams":
            assert [one for one, _, _ in rule_words.CHOICES[name]] == allowed
    assert all(rule_words.shape_words(name) for name in rules.SHAPES)


def test_the_form_asks_everything_once_and_the_ten_first():
    first = [name for _, _, names, _ in rule_words.SECTIONS for name in names]
    advanced = [name for _, _, _, names in rule_words.SECTIONS for name in names]
    assert sorted(first) == sorted(rules.BASIC)
    points = [f"scoring.{key}" for key in rule_words.PLAYER_POINTS + rule_words.TEAM_POINTS]
    assert sorted(first + advanced + points) == sorted([*every_setting(), "scoring"])


@pytest.mark.parametrize("preset", rules.PRESETS)
@pytest.mark.parametrize("teams", [2, 3, 8])
def test_the_rules_page_in_words(preset, teams):
    said = repr(rule_words.page(rules.make(preset), teams))
    assert not re.search(r"None,|weekly_run|per_series|\u2014|\bhis\b|\bhe\b", said)


def test_the_words_follow_the_rules():
    def said(**changes):
        return dict((asked, answer) for _, rows in rule_words.page(rules.make(**changes), 8) for asked, answer, _ in rows)
    assert said()["Objections needed"] == "4" and said(trades={"veto_votes": 2})["Objections needed"] == "2"
    assert said(lock={"hours_before": 1})["Line-ups lock"] == "1 hour before the week's first match"
    assert "Objections needed" not in said(trades={"veto": "none"}) and said(trades={"veto": "no_trades"})["Trades"] == "None"
    assert "Playoffs" not in said(season={"format": "points"}, playoffs={"teams": 0})
    assert said(draft={"pick_seconds": 0})["Time for each pick"] == "As long as they need"
    assert said(waivers={"mode": "rolling", "hours": 48})["They wait"] == "48 hours"


def test_what_is_under_advanced_is_said_outside():
    said = rule_words.advanced_now(["trades.veto_votes", "trades.veto_hours", "trades.deadline_week"], rules.make())
    assert said == "Objections that stop a trade: more than half of the others. Time to object: 24 hours. No more trades after: no deadline"


def test_the_example_is_added_up_with_the_leagues_own_points():
    example = rule_words.example(rules.make()["scoring"])
    assert example["parts"] == [24, -2, 6, 15.9, 2] and example["total"] == 45.9
    assert rule_words.example(rules.make(scoring={"kill": 0})["scoring"])["total"] == 21.9


def test_reading_the_form():
    from werkzeug.datastructures import MultiDict
    form = MultiDict([("scoring.assist", "1,5"), ("scoring.death", "\u22122"), ("season.roster", "Five roles"), ("playoffs.teams", "6"),
                      ("switches", "waivers.reset_weekly"), ("season.format", "h2h")])
    read = rules.check(leagues.read_rules(form, rules.make()))
    assert (read["scoring"]["assist"], read["scoring"]["death"], read["playoffs"]["teams"]) == (1.5, -2, 6)
    assert read["season"]["roster"] == rules.SHAPES["Five roles"]
    assert read["waivers"]["reset_weekly"] is False and read["waivers"]["free_add_costs_place"] is True
    form["season.format"] = "points"                     # the question about playoffs is hidden then
    assert rules.check(leagues.read_rules(form, rules.make()))["playoffs"]["teams"] == 0


def test_the_history_has_moves_and_trades(season):
    lines = leagues.happened(RUNNING)
    assert [line["kind"] for line in lines].count("trade") == 1 and lines == sorted(lines, key=lambda line: line["at"], reverse=True)
    trade = next(line for line in lines if line["kind"] == "trade")
    assert [row["name"] for row in trade["gave"]] == ["Viper"] and [row["name"] for row in trade["got"]] == ["Smash"]


def test_days_are_said_as_on_the_other_pages():
    assert helpers.day("2027-05-17") == "Mon 17 May" and rosters.match_date(FRIDAY, "Asia/Seoul") == "2027-05-15"
    assert issubclass(weeks.WeekError, Exception)
