"""Faults that a second look at the league pages found. Each test failed before its fault was put right."""

import html
import threading

import pytest

from database import connection as db
from database import leagues as store
from database import users
from services import draft, league_people, leagues, matchups, rule_words, rules, scoring, weeks
from tests.season_2027 import EMPTY, FINISHED, RUNNING
from tests.test_leagues import FRIDAY, SUMMER, close_it, fill_up, make, problems_of, summer  # noqa: F401
from tests.test_manage import address, browser, rules_form, send, text_of  # noqa: F401
from tests.website import COMMISSIONER, MANAGER, NEW_COMMISSIONER, STRANGER, sign_in


# ── Weeks that began without the league ──────────────────────────────────────

def first_days(league_id):
    return [week["starts_on"] for week in store.weeks(league_id)]


def test_a_week_that_began_without_the_league_does_not_come_back(season, set_clock):
    """The job that looks at the fixtures calls weeks.refresh() for running leagues too."""
    set_clock(2027, 5, 14, 17, 40)
    league_id = make(competition_id=2)
    fill_up(league_id, 3)
    assert first_days(league_id) == ["2027-05-17", "2027-05-24", "2027-05-31"]
    leagues.start_season(league_id, 2)
    for status in ("drafting", "active"):
        store.set_status(league_id, status)
        weeks.refresh(league_id, FRIDAY)                 # two matches of this week are still to come
        assert first_days(league_id) == ["2027-05-17", "2027-05-24", "2027-05-31"], status


def test_weeks_that_begin_between_the_setup_and_the_first_pick_are_left_out(summer, set_clock):
    set_clock(2027, 7, 10, 12)
    league_id = make()
    fill_up(league_id, 3)
    leagues.start_season(league_id, 2)
    set_clock(2027, 7, 20, 12)                           # the draft is late: one weekend has been played
    leagues.start_season(league_id, 2)
    assert first_days(league_id)[0] == "2027-07-19" and store.weeks(league_id)[0]["week_no"] == 1
    assert [week["kind"] for week in store.weeks(league_id)] == ["regular"] * 2 + ["playoff"] * 2


def test_the_last_week_for_trades_moves_with_the_weeks(summer, set_clock):
    league_id = make(trades={"deadline_week": 4})
    fill_up(league_id, 3)
    before = store.weeks(league_id)[3]["starts_on"]
    set_clock(2027, 7, 20, 12)
    leagues.start_season(league_id, 2)
    number = rules.for_day(league_id, "9999-12-31")["trades"]["deadline_week"]
    assert number == 3 and store.weeks(league_id)[number - 1]["starts_on"] == before


def test_a_typed_week_that_has_passed_is_not_still_to_play(season):
    db.query("""INSERT INTO fantasy_weeks (league_id, week_no, label, starts_on, ends_on, by_hand)
                VALUES (3, 1, 'Week 1', '2027-05-01', '2027-05-07', 1)""")
    line = next(line for line in leagues.checklist(EMPTY, FRIDAY) if line["title"] == "Weeks")
    assert line["state"] == "todo"


# ── Sending a form twice ─────────────────────────────────────────────────────

def test_two_taps_on_create_make_one_league(summer):
    assert make() == make()
    assert make() != make(now="2027-05-14T17:45:00Z")    # five minutes later it is meant


def test_two_taps_on_taking_over_a_team(browser):
    league_people.remove(RUNNING, 4)
    token = league_people.new_invite(RUNNING, 202, COMMISSIONER, FRIDAY)
    sign_in(browser, STRANGER)
    for _ in range(2):
        assert browser.post(f"/join/{token}").status_code == 302
    assert users.membership(RUNNING, STRANGER)["fantasy_team_id"] == 202
    assert league_people.look_at(token, 92, FRIDAY)["league"] is None    # for anybody else it is still used up


def test_two_people_want_the_last_place(summer):
    league_id = make(teams=2)
    token = league_people.invite_link(league_id, None, 2, FRIDAY)
    results = []

    def try_it(user_id):
        try:
            results.append(league_people.join(token, user_id, f"Team {user_id}", FRIDAY))
        except leagues.LeagueError:
            results.append(None)
    both = [threading.Thread(target=try_it, args=(user_id,)) for user_id in (91, 92)]
    [one.start() for one in both]
    [one.join() for one in both]
    assert sorted(results, key=str) == [league_id, None] and len(users.teams_in(league_id)) == 2


# ── Headlines that have to be true ───────────────────────────────────────────

def test_nothing_changes_soon_if_nothing_changes(browser):
    sign_in(browser, COMMISSIONER)
    for kill in ("3", "4", "3"):                         # the same as before, a change, and the change taken back
        send(browser, address(RUNNING, "rules"), **rules_form(RUNNING, name="The Rift Regulars", **{"scoring.kill": kill}))
        assert ("What changes soon" in text_of(browser.get(f"/l/{RUNNING}/rules"))) == (kill == "4"), kill


def test_the_votes_are_counted_with_the_teams_that_are_there(browser):
    """Ten places, but eight teams: four of the six others can stop a trade, not five of eight."""
    db.query("UPDATE leagues SET max_teams = 10 WHERE id = 2")
    db.query("UPDATE league_rules SET rules_json = json_set(rules_json, '$.trades.veto_votes', 0) WHERE league_id = 2")
    sign_in(browser, MANAGER)
    said = text_of(browser.get(f"/l/{RUNNING}/rules"))
    assert "Objections needed 4 More than half of the 6 managers" in said


def test_a_move_stays_with_the_person_who_made_it(browser):
    db.query("UPDATE roster_moves SET submitted_by = 4 WHERE league_id = 2 AND fantasy_team_id = 202")
    league_people.save_teams(RUNNING, {}, {202: 5, 203: 4})
    sign_in(browser, MANAGER)
    said = text_of(browser.get(f"/l/{RUNNING}/history"))
    assert "Tom added Quantum and dropped Duro" in said and "Sam claimed Ucal and dropped VicLa" in said


def test_a_change_that_never_started_is_not_coming_in_a_finished_league(browser):
    sign_in(browser, COMMISSIONER)
    send(browser, address(RUNNING, "rules"), **rules_form(RUNNING, name="The Rift Regulars", **{"scoring.kill": "4"}))
    close_it()
    assert "What changes soon" not in text_of(browser.get(f"/l/{RUNNING}/rules"))


def test_a_finished_league_does_not_say_its_rules_can_change(browser):
    sign_in(browser, MANAGER)
    assert "can change them" in text_of(browser.get(f"/l/{RUNNING}/rules"))
    assert "can change them" not in text_of(browser.get(f"/l/{FINISHED}/rules"))


def test_a_week_with_everything_in_it_does_not_wait_for_anybody(browser, set_clock):
    set_clock(2027, 5, 17, 1)                            # the week is over, and the job has not come round yet
    sign_in(browser, COMMISSIONER)
    assert "Week 6 is waiting for you" in text_of(browser.get(address(RUNNING, "")))
    db.query("UPDATE pro_series SET state = 'cancelled' WHERE competition_id = 2 AND state <> 'finished'")
    assert "waiting for you" not in text_of(browser.get(address(RUNNING, "")))


def test_apostrophes_stay_where_they_are(browser):
    assert rule_words.sentence("New teams can't join") == "New teams can't join."
    assert rule_words.sentence("choose one of ['h2h', 'points']") == "Choose one of these: h2h, points."
    sign_in(browser, COMMISSIONER)
    assert "New teams can't join any more. You can still" in send(browser, address(RUNNING, "invites/new"))[1]


def test_the_history_says_who_went_and_who_came(browser):
    sign_in(browser, COMMISSIONER)
    mid = {row["fantasy_team_id"]: row for row in store.owned(RUNNING) if row["role"] == "Mid"}
    send(browser, address(RUNNING, "rosters/200"), out=f"player:{mid[200]['player_id']}", why="Picked by accident",
         **{"in": f"player:{mid[201]['player_id']}"})
    sign_in(browser, MANAGER)
    assert ("Baron Nashor's Accountants gives up Calix and gets Faker. Faker It Till You Make It gives up Faker and gets Calix. "
            "Picked by accident") in text_of(browser.get(f"/l/{RUNNING}/history"))


# ── What must not be possible ────────────────────────────────────────────────

def test_nobody_gets_a_player_before_the_draft(summer, browser):
    """He would have an owner already, and then the last pick of the draft could not be saved."""
    league_id = make()
    fill_up(league_id, 3)
    team_id = users.teams_in(league_id)[0]["id"]
    sign_in(browser, COMMISSIONER)
    for status in ("setup", "drafting"):
        store.set_status(league_id, status)
        for path in ("rosters", f"rosters/{team_id}"):
            assert browser.get(address(league_id, path)).status_code == 302
        send(browser, address(league_id, f"rosters/{team_id}"), why="x", **{"in": "player:12"})
        assert store.owned(league_id) == [], status


@pytest.mark.parametrize("name", ["\u0000abc", "\u200b", "\u200d", "\u202e", "\u0000"])
def test_names_with_signs_that_nobody_can_see(browser, name):
    sign_in(browser, STRANGER)
    answer = browser.post("/leagues/new", data=rules_form(name="Nexus Nights", team_name=name, competition_id="2", teams="4"))
    assert answer.status_code in (302, 400)
    saved = db.query("SELECT name FROM fantasy_teams WHERE league_id > 3")
    assert [row["name"] for row in saved] == (["abc"] if "abc" in name else [])


def test_names_that_look_the_same_are_the_same(summer):
    league_id = make()
    assert problems_of(league_people.add_team, league_id, "Baron\u200b Nashville")
    assert league_people.add_team(league_id, "Family \U0001F468\u200d\U0001F469\u200d\U0001F467")    # an emoji made of three


@pytest.mark.parametrize("day, time, zone", [("9999-12-31", "23:59", "America/New_York"), ("0001-01-01", "00:00", "Asia/Seoul")])
def test_the_first_and_the_last_day_of_the_calendar(day, time, zone):
    assert "draft_day" in problems_of(leagues.read_moment, day, time, zone, FRIDAY)


def test_somebody_who_only_came_to_look_is_not_in_the_next_season(summer):
    close_it()
    token = league_people.new_invite(RUNNING, None, 2, FRIDAY)
    league_people.join(token, STRANGER, "", "2027-05-20T12:00:00Z")
    new_id = leagues.next_season(RUNNING, 2, SUMMER, None, "2027-05-20T12:00:00Z")
    assert users.membership(new_id, STRANGER) is None
    assert users.membership(new_id, 90) and len(store.members(new_id)) == len(store.members(RUNNING)) - 1


def test_a_link_to_start_a_team_does_not_open_a_closed_league(summer):
    league_id = make()
    token = league_people.invite_link(league_id, None, 2, FRIDAY)
    leagues.close(league_id, 2, None, FRIDAY)
    assert league_people.look_at(token, STRANGER, FRIDAY)["league"] is None


def test_a_new_link_for_one_team_leaves_the_other_links_alone(summer):
    league_id = make()
    team_id = league_people.add_team(league_id, "Smite Club")
    for_all, for_one = (league_people.new_invite(league_id, one, 2, FRIDAY) for one in (None, team_id))
    newer = league_people.new_invite(league_id, team_id, 2, FRIDAY)
    does = [league_people.look_at(token, STRANGER, FRIDAY)["does"] for token in (for_all, for_one, newer)]
    assert does == ["new team", "gone", "take over"]


def test_the_name_can_change_in_the_last_week_too(season):
    db.query("DELETE FROM matchups WHERE league_id = 2 AND week_no > 6")
    db.query("DELETE FROM fantasy_weeks WHERE league_id = 2 AND week_no > 6")
    same = rules.for_day(RUNNING, "9999-12-31")
    assert leagues.save_settings(RUNNING, 2, "Other name", None, same, "2027-05-15", FRIDAY) is None
    assert users.league(RUNNING)["name"] == "Other name"
    same["scoring"]["kill"] = 4
    assert "later week" in problems_of(leagues.save_settings, RUNNING, 2, "Third name", None, same, "2027-05-15", FRIDAY)["season"]
    assert users.league(RUNNING)["name"] == "Other name"


# ── The pages against the sums ───────────────────────────────────────────────

def test_the_example_on_the_rules_page_is_what_the_engine_pays():
    game = {"kills": 8, "deaths": 2, "assists": 4, "cs": 318, "win": 1}
    for preset in rules.PRESETS:
        weights = rules.make(preset, scoring={"assist": 0.75, "cs_per_10": 0.3})["scoring"]
        assert rule_words.example(weights)["total"] == scoring.player_points(game, weights)


def test_the_suggested_champion_tops_a_table_added_up_by_hand(season):
    """A running table: the points of every scored day, added up here without the app's own view."""
    db.query("DELETE FROM league_rules WHERE league_id = 2")
    store.add_first_rules(RUNNING, rules.make("Cup"))
    totals = {}
    for row in db.query("SELECT fantasy_team_id, points FROM scores WHERE league_id = 2"):
        totals[row["fantasy_team_id"]] = totals.get(row["fantasy_team_id"], 0) + row["points"]
    best = max(totals, key=totals.get)
    assert leagues.likely_champion(RUNNING) == best
    assert {row["team_id"]: row["points"] for row in matchups.standings(RUNNING)} == {team: round(total, 2) for team, total in totals.items()}
