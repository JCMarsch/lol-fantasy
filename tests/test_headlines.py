"""The sentences at the top of the pages (services/headlines.py). Only numbers and names go in, so every case
can be tried: level, nought to nought, nobody left, a difference too small to see."""

import pytest

from services import headlines


def side(who, points=0.0, projected=None, left=()):
    return {"who": who, "points": points, "projected": points if projected is None else projected, "left": list(left)}


def say_time(moment):
    return "Sat 09:00"


LIVE = [  # ours, projected, theirs, projected -> the sentence, first for you and then for two others
    (341.9, 636.0, 273.9, 455.6, "You lead by 68.0 and are projected to win by 180.4", "Ann leads by 68.0 and is projected to win by 180.4"),
    (50, 90, 40, 95, "You lead by 10.0, but are projected to lose by 5.0", "Ann leads by 10.0, but Tom is projected to win by 5.0"),
    (40, 95, 50, 90, "10.0 behind, but projected to win by 5.0", "Tom leads by 10.0, but Ann is projected to win by 5.0"),
    (40, 80, 50, 90, "10.0 behind and projected to lose by 10.0", "Tom leads by 10.0 and is projected to win by 10.0"),
    (40, 80, 40, 90, "Level, but projected to lose by 10.0", "Level, but Tom is projected to win by 10.0"),
    (0, 0, 0, 0, "Level and projected to finish level", "Level and projected to finish level"),
    (50, 80, 40, 80, "You lead by 10.0, but are projected to finish level", "Ann leads by 10.0, but it is projected to finish level"),
    (40, 80, 50, 80, "10.0 behind, but projected to finish level", "Tom leads by 10.0, but it is projected to finish level"),
]


@pytest.mark.parametrize("ours, ours_then, theirs, theirs_then, to_you, to_others", LIVE)
def test_a_matchup_in_play(ours, ours_then, theirs, theirs_then, to_you, to_others):
    them = side("Tom", theirs, theirs_then, ["Faker"])
    assert headlines.matchup("in play", side("You", ours, ours_then), them) == to_you
    assert headlines.matchup("in play", side("Ann", ours, ours_then), them) == to_others


def test_with_nobody_left_nothing_is_projected():
    assert headlines.matchup("in play", side("You", 50), side("Tom", 40)) == "You lead by 10.0, with nobody left to play"
    assert headlines.matchup("in play", side("You"), side("Tom")) == "Level, with nobody left to play"


@pytest.mark.parametrize("ours, theirs, to_you, to_others", [
    (90, 80, "Projected to win by 10.0", "Ann is projected to win by 10.0"),
    (80, 90, "Projected to lose by 10.0", "Tom is projected to win by 10.0"),
    (80, 80, "Projected to finish level", "Projected to finish level"),
    (0, 0, "You play Tom", "Ann against Tom"),                                   # nobody is known to play
])
def test_a_matchup_before_the_lock(ours, theirs, to_you, to_others):
    for state in ("open", "locked"):
        assert headlines.matchup(state, side("You", 0, ours), side("Tom", 0, theirs)) == to_you
        assert headlines.matchup(state, side("Ann", 0, ours), side("Tom", 0, theirs)) == to_others


@pytest.mark.parametrize("ours, theirs, winner, playoff, to_you, to_others", [
    (90, 80, "ours", False, "You won by 10.0", "Ann won by 10.0"),
    (80, 90, "theirs", False, "You lost by 10.0", "Tom won by 10.0"),
    (80, 80, None, False, "A draw, 80.0 each", "A draw, 80.0 each"),
    (0, 0, None, False, "A draw, 0.0 each", "A draw, 0.0 each"),
    (80.04, 80.02, "ours", False, "You won by less than 0.1", "Ann won by less than 0.1"),
    (80, 80, "ours", True, "Level, and you go through as the better seed", "Level, and Ann goes through as the better seed"),
    (80, 80, "theirs", True, "Level, but Tom goes through as the better seed", "Level, and Tom goes through as the better seed"),
])
def test_a_final_matchup(ours, theirs, winner, playoff, to_you, to_others):
    assert headlines.matchup("final", side("You", ours), side("Tom", theirs), winner, playoff) == to_you
    assert headlines.matchup("final", side("Ann", ours), side("Tom", theirs), winner, playoff) == to_others


def test_the_final_of_the_playoffs_says_who_won_the_league():
    assert headlines.matchup("final", side("You", 80), side("Tom", 80), "ours", True, last_match=True) == "You won the league"
    assert headlines.matchup("final", side("You", 80), side("Tom", 90), "theirs", True, last_match=True) == "Tom won the league"


def test_a_provisional_matchup_does_not_say_that_anybody_won():
    assert headlines.matchup("provisional", side("You", 90), side("Tom", 80)) == "You lead by 10.0"
    assert headlines.matchup("provisional", side("Ann", 80), side("Tom", 90)) == "Tom leads by 10.0"
    assert headlines.matchup("provisional", side("You", 80), side("Tom", 80)) == "Level"


def test_the_difference_is_the_one_a_reader_would_work_out():
    """12.26 and 10.04 stand there as 12.3 and 10.0. The real difference would be shown as 2.2."""
    assert headlines.gap_of(12.26, 10.04) == 2.3
    assert headlines.gap_of(None, 4) == -4


# ── The sentence under it ────────────────────────────────────────────────────

def week(**changes):
    return {"matches": [1], "first_start": "x", "locks_at": "y", "waiting": 0, "next": None, **changes}


def after(state, ours=side("You", 90), theirs=side("Tom", 80), others=(), gaps=False, **changes):
    return headlines.matchup_more(state, ours, theirs, week(**changes), say_time, others, gaps)


def test_before_the_first_match():
    assert after("open") == "Rosters lock Sat 09:00. First series Sat 09:00."
    assert after("open", opens_at="z") == "Rosters open again Sat 09:00 and lock Sat 09:00. First series Sat 09:00."
    assert after("open", locks_at=None) == "Nothing played yet. First series Sat 09:00."
    assert after("locked") == "Rosters are locked. First series Sat 09:00."
    assert after("locked", first_start=None) == "Rosters are locked. The times are not known yet."
    assert after("open", matches=[]) == "No matches are known for this week yet."


def test_who_plays_next():
    you, tom = side("You", left=[1]), side("Tom", left=[1])
    match = {"start": "x", "begun": False, "ours": ["Doran", "Kanavi"], "theirs": ["Faker"]}
    assert after("in play", you, tom, next=match) == "Doran and Kanavi play next, Sat 09:00."
    assert after("in play", you, side("Tom"), next=match) == "Doran and Kanavi play next, Sat 09:00. Tom has nobody left."
    match = {**match, "ours": []}
    assert after("in play", you, tom, next=match) == "Faker plays next for Tom, Sat 09:00."
    assert after("in play", side("You"), tom, next=match) == "Faker plays next for Tom, Sat 09:00. You have nobody left."
    assert after("in play", you, tom, next={**match, "begun": True}) == \
        "Faker started Sat 09:00 for Tom. That match is not counted yet."
    assert after("in play", you, tom, next={**match, "start": None}) == "Faker still plays for Tom. The time is not known yet."


def test_when_nobody_is_left():
    assert after("in play", waiting=2) == "The matches that are left change nothing here."
    assert after("in play") == "The result becomes final when the week is over."
    assert after("provisional", waiting=1) == "Waiting for the results of 1 more series. After that it is final."
    assert after("provisional") == "Every series is counted. The result becomes final at the next check."


@pytest.mark.parametrize("others, text", [
    ((), "This is"),                                                             # two teams: there are no others
    ((10,), "Your score would have beaten the one team you did not play."),
    ((90,), "Your score would not have beaten the one team you did not play."),
    ((10, 20), "Your score would have beaten both teams you did not play."),
    ((100, 90), "Your score would have beaten neither of the two teams you did not play."),
    ((10, 10, 20), "Your score would have beaten all 3 teams you did not play."),
    ((100, 90, 95), "Your score would have beaten none of the 3 teams you did not play."),
    ((100, 10, 20), "Your score would have beaten 2 of the 3 teams you did not play."),
])
def test_how_lucky_it_was(others, text):
    assert after("final", others=others).startswith(text)
    assert after("final", others=others).endswith("This is the result unless a correction comes in.")


def test_missing_statistics_are_mentioned():
    assert after("final", gaps=True) == "Some statistics are missing, so it can still change."


# ── The table ────────────────────────────────────────────────────────────────

def table(*rows):
    """(place, name, points): the first one has number 1."""
    return [{"team_id": number, "place": place, "name": f"Team {who}", "who": who, "points": points}
            for number, (place, who, points) in enumerate(rows, 1)]


def test_your_place():
    four = table((1, "Ann", 9), (2, "You", 7), (2, "Tom", 7), (4, "Eve", 0))
    assert headlines.table_now(four, 2, 2, True) == "You're level in 2nd, in the playoff places"
    assert headlines.table_now(four, 4, 2, True) == "You're 4th, outside the playoff places"
    assert headlines.table_now(four, 4, 0, True) == "You're 4th of 4"
    assert headlines.table_now(four, 4, 2, True, is_closed=True) == "You finished 4th, outside the playoffs"
    assert headlines.table_now(four, None, 2, True) == "Team Ann leads the table"
    assert headlines.table_now(four, 4, 2, False) == "All level before the first result"
    assert headlines.table_now([], None, 0, False) == "No teams yet"
    assert headlines.projected_place(four, 2, "Week 6", 2) == "You'd be level in 2nd, in the playoff places, if week 6 ends as projected"
    assert headlines.projected_place(four, None, "Week 6") == "The table if week 6 ends as projected"


def test_how_far_away_the_others_are():
    four = table((1, "Ann", 90.5), (2, "You", 70), (2, "Tom", 70), (4, "Eve", 0))
    assert headlines.running_table(four, 2) == "20.5 behind Ann, level with Tom and 70.0 ahead of Eve."
    assert headlines.running_table(table((1, "You", 9.04), (2, "Tom", 9.01)), 1) == "Less than 0.1 ahead of Tom."
    assert headlines.running_table(four, 4) == "70.0 behind Tom."
    assert headlines.running_table(table((1, "You", 0), (1, "Tom", 0)), 1) == "Level with Tom."
    assert headlines.running_table(four, None) == headlines.running_table(four[:1], 1) == ""


def test_what_this_week_can_change():
    assert headlines.what_if("Priya", 2, 5) == \
        "If the other matchups go as projected: beat Priya and you'd be 2nd, lose and you'd be 5th."
    assert headlines.what_if("Priya", 1, 1) == "If the other matchups go as projected, you'd be 1st whether you beat Priya or not."


def test_who_won():
    two = table((1, "You", 9), (1, "Tom", 9))
    assert headlines.finished(two, 1, 1) == "You won the league"
    assert headlines.finished(two, 1, 2) == "Tom won the league"
    assert headlines.finished(two, 1, None) == "You and Tom finished level at the top"
    assert headlines.finished(table((1, "Ann", 9)), None, None) == "The season is over"


def test_who_you_meet():
    assert headlines.who_you_meet("Tom", "Beth", "Wed 19 May") == "Tom now. Beth next, from Wed 19 May."
    assert headlines.who_you_meet("bye", "Beth", "Wed 19 May") == "A bye now. Beth next, from Wed 19 May."
    assert headlines.who_you_meet("Tom", "bye", "Wed 19 May") == "Tom now. A bye next, from Wed 19 May."
    assert headlines.who_you_meet("Tom", "", "") == "Tom now."
    assert headlines.who_you_meet("", "Beth", "Wed 19 May") == "Beth next, from Wed 19 May."
    assert headlines.who_you_meet("", "", "") == ""


def test_long_lists_become_a_number():
    assert headlines.listing(["A", "B", "C"]) == "A, B and C"
    assert headlines.listing(["A", "B", "C", "D"]) == "4 players"
    assert headlines.listing([]) == ""


@pytest.mark.parametrize("why", ["bye", "out", "early", "watching", "none"])
def test_a_week_without_a_matchup(why):
    title, say = headlines.week_alone(why, "Semi-finals")
    assert title and say.endswith(".")
