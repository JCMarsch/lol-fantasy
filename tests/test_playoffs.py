"""Drawing the season, playoffs that move winners on, and the champion (services/matchups.py)."""

import pytest

from database import connection as db
from services import matchups, notify, rules, scoring, weeks
from tests.helpers import roster, set_rules
from tests.league_maker import (LEAGUE, by_strength, champion, give_points, make_league_of, match_day, play,
                                playoff_rows)


@pytest.fixture(autouse=True)
def before_the_season(set_clock):
    set_clock(2027, 4, 1, 10)


def everything():
    return [tuple(row) for row in db.query("SELECT * FROM matchups WHERE league_id = ? ORDER BY id", (LEAGUE,))]


def log(action):
    return [row["message"] for row in db.query("SELECT * FROM league_log WHERE league_id = ? AND action = ?", (LEAGUE, action))]


def play_regular_weeks(teams, last_week):
    for week_no in range(1, last_week + 1):
        play(week_no, by_strength(teams))


# ── Drawing ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("teams", [2, 3, 5, 8, 12, 13])
def test_the_season_is_drawn_for_any_number_of_teams(site, teams):
    make_league_of(teams, playoffs=2)
    for week_no in range(1, 9):
        playing = [team for row in db.query("SELECT * FROM matchups WHERE league_id = 7 AND week_no = ?", (week_no,))
                   for team in (row["home_team_id"], row["away_team_id"])]
        assert len(playing) == len(set(playing)) == teams - teams % 2           # everybody once, one bye if odd
    assert playoff_rows("week_no, home_team_id, away_team_id, home_seed, away_seed") == [(9, None, None, 1, 2)]


@pytest.mark.parametrize("places, kinds", [(0, "RRRRRRRRR"), (2, "RRRRRRRRP"), (3, "RRRRRRRPP"), (4, "RRRRRRRPP"), (8, "RRRRRRPPP")])
def test_the_last_weeks_are_the_playoffs(site, places, kinds):
    make_league_of(8, playoffs=places)
    stored = [row["kind"][0].upper() for row in db.query("SELECT kind FROM fantasy_weeks WHERE league_id = 7 ORDER BY week_no")]
    assert "".join(stored) == kinds
    assert len(playoff_rows()) == max(0, places - 1)


def test_drawing_twice_changes_nothing(site):
    make_league_of(8, playoffs=4)
    before = everything()
    matchups.draw(LEAGUE)
    assert everything() == before


def test_more_playoff_teams_before_the_season(site):
    make_league_of(8, playoffs=4)
    set_rules(LEAGUE, rules.make(playoffs={"teams": 8}))
    matchups.draw(LEAGUE)
    assert [row[0] for row in playoff_rows("week_no")] == [7, 7, 7, 7, 8, 8, 9]
    assert db.one("SELECT COUNT(*) FROM matchups WHERE league_id = 7 AND kind = 'regular'")[0] == 6 * 4


def test_a_week_that_has_begun_keeps_its_matchups(site, set_clock):
    make_league_of(4, playoffs=2, number_of_weeks=4)
    roster(LEAGUE, 700, Mid="Chovy")
    db.query("DELETE FROM matchups WHERE league_id = 7 AND week_no = 1")
    db.query("INSERT INTO matchups (league_id, week_no, home_team_id, away_team_id) VALUES (7, 1, 703, 702), (7, 1, 701, 700)")
    set_clock(2027, 4, 7, 8)                                                    # rosters of week 1 are locked
    before = everything()
    matchups.draw(LEAGUE)
    assert everything() == before


def test_a_draft_in_week_3_starts_the_matchups_in_week_3(site, set_clock):
    make_league_of(4, playoffs=0, number_of_weeks=6, draw=False)
    set_clock(2027, 4, 17, 12)
    roster(LEAGUE, 700, day="2027-04-18", Mid="Chovy")
    matchups.draw(LEAGUE)
    assert [row["week_no"] for row in db.query(
        "SELECT DISTINCT week_no FROM matchups WHERE league_id = 7 ORDER BY week_no")] == [3, 4, 5, 6]


def test_sentences_when_it_cannot_be_drawn(site):
    make_league_of(8, playoffs=8, number_of_weeks=3, draw=False)
    with pytest.raises(matchups.MatchupError, match="3 weeks and the playoffs alone need 3"):
        matchups.draw(LEAGUE)
    assert everything() == []
    db.query("DELETE FROM fantasy_weeks WHERE league_id = 7")
    with pytest.raises(matchups.MatchupError, match="no weeks yet"):
        matchups.draw(LEAGUE)


def test_a_running_table_has_no_matchups(site):
    make_league_of(5, points=True)
    assert everything() == []


def test_half_a_draw_is_no_draw(site, monkeypatch):
    make_league_of(8, playoffs=4, draw=False)
    monkeypatch.setattr(matchups, "_draw_playoffs", lambda *args: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        matchups.draw(LEAGUE)
    assert everything() == []
    assert db.one("SELECT COUNT(*) FROM fantasy_weeks WHERE league_id = 7 AND kind = 'playoff'")[0] == 0


# ── Winners move on ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("teams, places", [(2, 2), (3, 3), (5, 5), (8, 8), (8, 4), (13, 6), (5, 4), (3, 8)])
def test_the_playoffs_end_with_a_champion(site, teams, places):
    places = min(teams, places)
    make_league_of(teams, playoffs=places)
    first_playoff_week = 10 - len(matchups.playoff_rounds(places))
    play_regular_weeks(teams, first_playoff_week - 1)
    order = [team["team_id"] for team in matchups.standings(LEAGUE)]
    assert champion() is None
    for week_no in range(first_playoff_week, 10):
        rows = db.query("SELECT * FROM matchups WHERE league_id = 7 AND week_no = ?", (week_no,))
        assert rows and all(row["home_team_id"] and row["away_team_id"] for row in rows)
        # The better seed loses every match, so the one who starts lowest goes all the way.
        play(week_no, {order[seed - 1]: 50.0 + seed for seed in range(1, places + 1)})
    assert champion() == order[places - 1]
    assert db.one("SELECT status FROM leagues WHERE id = 7")[0] == "active"      # closing it is for the commissioner


def test_seeds_by_the_table_and_a_tie_goes_to_the_better_seed(site):
    make_league_of(5, playoffs=4)
    play_regular_weeks(5, 7)
    assert playoff_rows("home_team_id, away_team_id, home_seed, away_seed") == [
        (700, 703, 1, 4), (701, 702, 2, 3), (None, None, None, None)]
    play(8, {700: 80, 703: 80, 701: 0, 702: 0})
    assert playoff_rows()[2] == (700, 701, None)
    play(9, {700: 0, 701: 0})
    assert champion() == 700


def test_writing_results_twice_changes_nothing(site):
    make_league_of(8, playoffs=4)
    play_regular_weeks(8, 7)
    play(8, by_strength(8))
    before = everything(), log("playoffs_in_doubt"), champion()
    for week_no in (7, 8, 8):
        matchups.write_results(LEAGUE, match_day(week_no))
    assert (everything(), log("playoffs_in_doubt"), champion()) == before


def test_a_result_that_is_cut_off_half_way_leaves_nothing(site, monkeypatch):
    make_league_of(8, playoffs=4)
    play_regular_weeks(8, 6)
    before = everything()
    monkeypatch.setattr(matchups, "_store_champion", lambda league_id: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        play(7, by_strength(8))
    assert everything() == before
    assert db.one("SELECT finalised_at FROM fantasy_weeks WHERE league_id = 7 AND week_no = 7")[0] is None


def test_weeks_closed_in_the_wrong_order(site):
    make_league_of(4, playoffs=4, number_of_weeks=4)
    play(1, by_strength(4))
    play(3, by_strength(4))                                                      # the semi-finals, nobody is in them yet
    assert champion() is None and playoff_rows()[0] == (None, None, None)
    play(2, by_strength(4))
    assert playoff_rows() == [(700, 703, 700), (701, 702, 701), (700, 701, None)]
    play(4, by_strength(4))
    assert champion() == 700


# ── Corrections that come late ───────────────────────────────────────────────

def correct(week_no, points):
    give_points(week_no, points)
    matchups.write_results(LEAGUE, match_day(week_no))


def test_a_correction_before_the_next_round_moves_the_right_team_on(site, set_clock):
    make_league_of(4, playoffs=4)
    play_regular_weeks(4, 7)
    play(8, by_strength(4))
    set_clock(2027, 5, 31, 9)                                                    # Monday of the final, rosters still open
    correct(8, {703: 500})
    assert playoff_rows()[2] == (703, 701, None) and matchups.seats_in_doubt(LEAGUE) == []


def test_a_correction_after_the_next_round_began_is_for_the_commissioner(site, set_clock, monkeypatch):
    sent = []
    monkeypatch.setattr(notify, "send", lambda people, league_id, kind, text, url: sent.append((people, text)))
    make_league_of(4, playoffs=4)
    play_regular_weeks(4, 7)
    play(8, by_strength(4))
    set_clock(2027, 6, 2, 7)                                                     # rosters for the final are locked
    correct(8, {703: 500})
    correct(8, {703: 501})
    assert playoff_rows()[2] == (700, 701, None)                                 # nobody is thrown out of a final by a job
    assert len(sent) == 1 and sent[0][0] == [700] and "Team 703 should be playing instead of Team 700" in sent[0][1]
    assert log("playoffs_in_doubt") == [sent[0][1]]

    assert matchups.seat_again(LEAGUE, 700) == 1
    assert playoff_rows()[2] == (703, 701, None)
    assert matchups.seat_again(LEAGUE, 700) == 0                                 # a second click does nothing
    assert len(log("playoffs_corrected")) == 1


def test_putting_a_finished_final_right(site, set_clock):
    make_league_of(4, playoffs=4)
    play_regular_weeks(4, 7)
    play(8, by_strength(4))
    play(9, by_strength(4))
    set_clock(2027, 6, 8, 7)
    assert champion() == 700
    correct(8, {703: 500})
    assert champion() == 700
    matchups.seat_again(LEAGUE, 700)
    assert playoff_rows()[2] == (703, 701, 701) and champion() == 701            # 170 against 190 in the final


def test_a_correction_of_the_table_swaps_two_seeds(site, set_clock):
    """Both seats change at once, and for a moment neither team may sit twice."""
    make_league_of(4, playoffs=4)
    play_regular_weeks(4, 7)
    set_clock(2027, 5, 24, 9)
    for week_no in range(1, 8):
        correct(week_no, {700: 190.0, 701: 200.0})
    assert playoff_rows() == [(701, 703, None), (700, 702, None), (None, None, None)]


def test_the_seeds_stay_once_the_first_round_has_begun(site, set_clock, monkeypatch):
    monkeypatch.setattr(notify, "send", lambda *details: None)
    make_league_of(4, playoffs=4)
    play_regular_weeks(4, 7)
    set_clock(2027, 5, 26, 7)                                                    # rosters for the semi-finals are locked
    for week_no in range(1, 8):
        correct(week_no, {700: 190.0, 701: 200.0})
    assert playoff_rows()[:2] == [(700, 703, None), (701, 702, None)]
    assert len(matchups.seats_in_doubt(LEAGUE)) == 2                             # the commissioner is asked


def test_a_correction_of_the_final_changes_the_champion(site):
    make_league_of(2, playoffs=2)
    play_regular_weeks(2, 8)
    play(9, by_strength(2))
    assert champion() == 700
    correct(9, {701: 999})
    assert champion() == 701


# ── A champion without playoffs ──────────────────────────────────────────────

def test_the_top_of_a_running_table_is_the_champion_when_all_is_over(site):
    make_league_of(3, points=True, number_of_weeks=2)
    play(1, by_strength(3))
    assert champion() is None
    play(2, by_strength(3))
    assert champion() == 700


def test_a_level_top_has_no_champion(site):
    make_league_of(3, points=True, number_of_weeks=1)
    play(1, {700: 50, 701: 50, 702: 1})
    assert champion() is None and [team["place"] for team in matchups.standings(LEAGUE)] == [1, 1, 3]


def test_no_champion_while_the_competition_goes_on(site):
    make_league_of(3, points=True, number_of_weeks=1)
    db.query("UPDATE competitions SET ends_on = '2027-06-06' WHERE id = 2")
    play(1, by_strength(3))
    assert champion() is None


# ── The table ────────────────────────────────────────────────────────────────

def test_the_table_does_not_show_points_of_an_open_week(site):
    make_league_of(2, playoffs=2)
    play(1, {700: 100, 701: 90})
    give_points(2, {700: 40, 701: 30})
    first, second = matchups.standings(LEAGUE)
    assert (first["points"], first["against"], second["points"], second["against"]) == (100, 90, 90, 100)


def test_the_table_as_it_would_stand(site):
    make_league_of(2, playoffs=2)
    play(1, {700: 100, 701: 90})
    after = matchups.standings_if(LEAGUE, 2, {700: 10, 701: 80})
    assert [(team["team_id"], team["won"], team["points"]) for team in after] == [(701, 1, 170), (700, 1, 110)]
    forced = matchups.standings_if(LEAGUE, 2, {700: 10, 701: 80}, winner=700)
    assert forced[0]["team_id"] == 700 and forced[0]["won"] == 2
    assert matchups.standings(LEAGUE)[0]["points"] == 100


def test_a_running_table_as_it_would_stand_counts_a_week_once(site):
    make_league_of(2, points=True)
    give_points(1, {700: 40, 701: 30})
    assert [team["points"] for team in matchups.standings(LEAGUE)] == [40, 30]
    assert [team["points"] for team in matchups.standings_if(LEAGUE, 1, {700: 45, 701: 80})] == [80, 45]


def test_the_job_closes_the_playoffs_too(site, set_clock):
    """The way it really happens: the last series is finished, the day is scored, the league round closes the week."""
    make_league_of(2, playoffs=2, number_of_weeks=2)
    for week_no in (1, 2):
        db.query("UPDATE pro_series SET state = 'finished' WHERE match_date = ?", (match_day(week_no),))
        weeks.close_due(LEAGUE, f"2027-04-{12 + 7 * (week_no - 1)}T01:00:00Z")
        scoring.score_waiting_days()
    assert champion() == 700                                                     # 0 against 0, and 700 is the better seed
