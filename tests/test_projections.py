"""Expected points: services/projections.py. The draft and every page use the same numbers."""

import time

import pytest

from database import connection as db
from services import draft, projections, rules
from tests.helpers import fixture, make_league, pid, player, pro_team, roster, series, set_rules, tid

DAY = "2027-05-01"
GAME = (4, 2, 6, 250, 1)                                 # kills, deaths, assists, CS, won: 33.5 points in league 2
ALL_LOST = (4, 2, 6, 250, 0)                             # the same and lost: 31.5
CHOVY, FAKER, RULER = "Chovy", "Faker", "Ruler"


def details(*names, league_id=2, day=DAY):
    items = [player(name) for name in names]
    found = projections.details(league_id, items, day)
    return [found[item] for item in items]


@pytest.fixture
def fresh(site):
    """League 2 without the games of 2026, so that every number can be worked out by hand."""
    db.query("DELETE FROM pro_games")


# ── One game ─────────────────────────────────────────────────────────────────

def test_somebody_who_always_plays_the_same_gets_that(fresh):
    for day in range(1, 6):
        series(f"2027-04-0{day}", "Gen.G", "T1", [{CHOVY: GAME}] * 2)
    assert projections.for_items(2, [player(CHOVY)], DAY) == {player(CHOVY): 33.5}


def test_the_role_average_counts_like_four_games(fresh):
    series("2027-04-01", "Gen.G", "T1", [{CHOVY: (0, 0, 0, 0, 1), RULER: (9, 0, 9, 300, 1)}])
    series("2027-04-02", "T1", "Gen.G", [{FAKER: (10, 0, 0, 0, 1)}])
    chovy, faker, ruler = details(CHOVY, FAKER, RULER)
    # Mids made 2 and 32, so 17 on average. All games were won, so nothing is added for winning.
    assert chovy["points"] == round((2 + 4 * 17) / 5, 2) and faker["points"] == round((32 + 4 * 17) / 5, 2)
    assert ruler["points"] == ruler["average"] == 57.5                                # the only ADC with a game
    assert chovy["average"] == 2 and chovy["last"] == [2.0]


def test_without_any_game_it_is_the_role_average(fresh):
    series("2027-04-02", "T1", "Gen.G", [{FAKER: (10, 0, 0, 0, 1)}] * 2)
    [chovy] = details(CHOVY)
    assert chovy == {"points": 32.0, "average": None, "last": [], "games": 0, "sure": "guess"}
    # Nobody of his role has played either: then it is the average of all players.
    assert details(RULER)[0]["points"] == 32.0


def test_with_nothing_stored_at_all_there_is_no_number(fresh):
    items = [player(CHOVY), pro_team("T1")]
    assert projections.for_items(2, items, DAY) == dict.fromkeys(items)
    assert projections.still_to_come(2, items, "2027-04-05", "2027-04-11") == dict.fromkeys(items, 0)
    assert draft.projected_points(2) == {}


@pytest.mark.parametrize("games, sure, words", [
    (0, "guess", "No games yet, so this is the average for the role."),
    (1, "guess", "Only 1 game so far, so this is a rough guess."),
    (2, "guess", "Only 2 games so far, so this is a rough guess."),
    (3, "rough", "Only 3 games so far, so this is a rough guess."),
    (8, "good", "From the last 8 games.")])
def test_it_says_how_sure_it_is(fresh, games, sure, words):
    series("2027-04-01", "T1", "Gen.G", [{FAKER: GAME}])
    for number in range(games):
        series(f"2027-04-{number + 2:02d}", "Gen.G", "T1", [{CHOVY: GAME}])
    [chovy] = details(CHOVY)
    assert (chovy["games"], chovy["sure"], projections.sure_text(chovy)) == (games, sure, words)


def test_only_the_last_twenty_games_from_before_the_day_count(fresh):
    series("2027-04-01", "Gen.G", "T1", [{CHOVY: (50, 0, 0, 0, 1)}])                  # too long ago
    for number in range(20):
        series(f"2027-04-{number + 2:02d}", "Gen.G", "T1", [{CHOVY: GAME}])
    series(DAY, "Gen.G", "T1", [{CHOVY: (50, 0, 0, 0, 1)}])                           # not known on that day
    [chovy] = details(CHOVY)
    assert (chovy["games"], chovy["points"], chovy["last"]) == (20, 33.5, [33.5] * 5)
    assert details(CHOVY, day="2027-05-02")[0]["last"][-1] == 152.0                   # the newest stands at the end


def test_cancelled_matches_and_blank_statistics_do_not_count(fresh):
    series("2027-04-01", "Gen.G", "T1", [{CHOVY: GAME}])
    struck_off = series("2027-04-02", "Gen.G", "T1", [{CHOVY: (50, 0, 0, 0, 1)}])
    db.query("UPDATE pro_series SET state = 'cancelled' WHERE id = ?", (struck_off,))
    series("2027-04-03", "Gen.G", "T1", [{CHOVY: (None, 2, 6, 250, 1)}])
    [chovy] = details(CHOVY)
    assert (chovy["games"], chovy["points"]) == (1, 33.5)


def test_last_season_counts_before_the_new_one_has_begun(site):
    """At the draft nobody has played a game of the new season."""
    assert db.one("SELECT 1 FROM pro_series WHERE competition_id = 2") is None
    [chovy] = details(CHOVY)
    assert chovy["games"] > 0 and chovy["points"] > 0


def test_every_league_gets_its_own_scoring(fresh):
    make_league(4, (6,))
    set_rules(4, rules.make("Like 2026", scoring={"kill": 10}))
    series("2027-04-01", "Gen.G", "T1", [{CHOVY: GAME}])
    assert details(CHOVY)[0]["points"] == 33.5 and details(CHOVY, league_id=4)[0]["points"] == 33.5 + 4 * 7


# ── Winning ──────────────────────────────────────────────────────────────────

def test_a_better_pro_team_is_worth_a_little(fresh):
    """Two mids with the same games. One of them now plays for the team that wins."""
    for number in range(1, 9):
        series(f"2027-04-0{number}", "Gen.G", "T1", [{RULER: GAME}])                  # Gen.G wins everything
        series(f"2027-04-1{number}", "T1", "Gen.G", [{"Keria": ALL_LOST}])            # T1 loses everything
        series(f"2027-04-2{number}", "Hanwha Life Esports", "BNK FEARX", [{"Zeka": GAME if number % 2 else ALL_LOST}])
    chovy, faker, zeka = details(CHOVY, FAKER, "Zeka")                                # chovy and faker: no games
    assert faker["points"] < zeka["points"] < chovy["points"]
    assert chovy["points"] - faker["points"] < 2                                      # winning pays 2 points here


def test_a_harder_match_is_worth_less(fresh):
    for number in range(1, 9):
        series(f"2027-04-0{number}", "Gen.G", "BNK FEARX", [{CHOVY: GAME if number % 2 else ALL_LOST}])
        series(f"2027-04-1{number}", "T1", "BNK FEARX", [{FAKER: GAME}])              # T1 wins everything
        series(f"2027-04-1{number}", "BNK FEARX", "Kiwoom DRX", [{"VicLa": ALL_LOST}])
    match = fixture("2027-05-05")                                                     # Gen.G v T1
    hard = projections.still_to_come(2, [player(CHOVY)], DAY, "2027-05-09")[player(CHOVY)]
    db.query("UPDATE pro_series SET team_b_id = ? WHERE id = ?", (tid("BNK FEARX"), match))
    easy = projections.still_to_come(2, [player(CHOVY)], DAY, "2027-05-09")[player(CHOVY)]
    assert 0 < hard < easy


# ── Pro teams ────────────────────────────────────────────────────────────────

def test_a_pro_team_with_its_bonuses(fresh):
    """Win 5, baron 1 and 2 dragons make 8 a game. A clean 3-0 pays 3 more, so 1 more per game."""
    series("2027-04-01", "Gen.G", "T1", [{CHOVY: GAME}] * 3, best_of=5)
    facts = projections.details(2, [pro_team("Gen.G")], DAY)[pro_team("Gen.G")]
    assert facts["points"] == 9.0 and facts["last"] == [9.0] * 3


def test_a_pro_team_without_games_is_not_measured_with_players(fresh):
    series("2027-04-01", "Gen.G", "T1", [{CHOVY: GAME}] * 2)
    assert projections.for_items(2, [pro_team("BNK FEARX")], DAY)[pro_team("BNK FEARX")] < 9


# ── The matches still to come ────────────────────────────────────────────────

def test_a_week_is_the_sum_of_its_matches(fresh):
    series("2027-04-01", "Gen.G", "T1", [{CHOVY: GAME}] * 2)
    items = [player(CHOVY), player(RULER), pro_team("Gen.G"), player("Zeka")]
    before = projections.still_to_come(2, items, "2027-05-03", "2027-05-09")
    assert before == dict.fromkeys(items, 0)
    first, second = fixture("2027-05-05"), fixture("2027-05-08")
    week = projections.still_to_come(2, items, "2027-05-03", "2027-05-09")
    # "Every game counts" in this league, and a best of 3 takes 2.4 games on average. Two matches.
    assert week[player(CHOVY)] == pytest.approx(33.5 * 2.4 * 2, abs=2)
    assert week[player("Zeka")] == 0 and week[pro_team("Gen.G")] > 0

    db.query("UPDATE pro_series SET state = 'finished', wins_a = 2 WHERE id = ?", (first,))
    # It is over, but without statistics nobody has points from it yet, so they are still to come.
    assert projections.still_to_come(2, items, "2027-05-03", "2027-05-09") == week
    for game_no in (1, 2):
        db.query("INSERT INTO pro_games (series_id, game_no, source, source_game_id) VALUES (?, ?, 'test', ?)",
                 (first, game_no, f"counted-{game_no}"))
    left = projections.still_to_come(2, items, "2027-05-03", "2027-05-09")
    assert left[player(CHOVY)] == pytest.approx(week[player(CHOVY)] / 2, abs=.1)
    db.query("UPDATE pro_series SET state = 'cancelled' WHERE id = ?", (second,))
    assert projections.still_to_come(2, items, "2027-05-03", "2027-05-09") == dict.fromkeys(items, 0)


def test_a_benched_player_has_nothing_to_come(fresh):
    series("2027-04-01", "Gen.G", "T1", [{CHOVY: GAME}] * 2)
    fixture("2027-05-05")
    roster(2, 200, Mid=CHOVY)
    db.query("UPDATE competition_players SET active = 0 WHERE player_id = ?", (pid(CHOVY),))
    assert projections.still_to_come(2, [player(CHOVY)], "2027-05-03", "2027-05-09") == {player(CHOVY): 0}
    assert details(CHOVY)[0]["points"] == 33.5           # what he makes when he plays is still known


@pytest.mark.parametrize("mode, best_of, played, left", [
    ("per_series", 3, 0, 2), ("per_series", 3, 1, 1), ("per_series", 3, 2, 0), ("per_series", 5, 0, 3),
    ("every_game", 3, 0, 2.4), ("every_game", 1, 0, 1), ("every_game", 5, 0, 3.9), ("every_game", 3, 3, 0)])
def test_how_many_games_a_match_still_pays(mode, best_of, played, left):
    assert projections.games_left(mode, best_of, played) == left


# ── In the draft, and how long it takes ──────────────────────────────────────

def test_the_draft_uses_the_same_numbers(site):
    points = draft.projected_points(2, now=1_806_000_000_000)
    assert points["player:%d" % pid(CHOVY)] == projections.for_items(2, [player(CHOVY)], "2027-03-26")[player(CHOVY)]
    assert len(points) == db.one("SELECT COUNT(*) FROM league_players WHERE league_id = 2")[0] \
        + db.one("SELECT COUNT(*) FROM league_pro_teams WHERE league_id = 2")[0]


def test_a_whole_league_takes_a_fraction_of_a_second(season):
    """The draft room asks once a second. The numbers are frozen at kick-off, but the lobby works them out."""
    items = [("player", row["player_id"]) for row in db.query("SELECT player_id FROM league_players WHERE league_id = 2")]
    start = time.perf_counter()
    projections.still_to_come(2, items, "2027-05-10", "2027-05-16")
    assert time.perf_counter() - start < 0.5             # 0.02 on an ordinary computer


def test_the_projected_final_only_moves_when_matches_end(season):
    """Results of this week may not change the usual rate, or the number would jump for no visible reason."""
    before = projections.details(2, [("player", 42)], "2027-05-10")
    db.query("DELETE FROM pro_games WHERE series_id IN (SELECT id FROM pro_series WHERE match_date >= '2027-05-10')")
    assert projections.details(2, [("player", 42)], "2027-05-10") == before
