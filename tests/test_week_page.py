"""This week, any other week, and the matchup of two others, through the real website.

The crawls in test_guard.py, test_isolation.py and test_arch.py open these pages too. Here is what they say.
"""

import html
import re

import pytest
from flask import g

from database import connection as db
from services import matchups, scoring, week_facts
from tests.helpers import roster, series, swap
from tests.league_maker import LEAGUE, by_strength, give_points, make_league_of, match_day, play
from tests.website import sign_in

ALEX, PRIYA, WATCHER, STRANGER, NEWCOMER = 2, 3, 90, 91, 92
FINISHED, RUNNING, EMPTY = 1, 2, 3


def words(page):
    """What a reader sees: no tags, and every gap is one space."""
    text = re.sub(r"<(script|head)\b.*?</\1>", " ", page, flags=re.S)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"\s+([,.:])", r"\1", re.sub(r"\s+", " ", text))


def read(client, user_id, address):
    sign_in(client, user_id)
    answer = client.get(address)
    assert answer.status_code == 200, f"{address}: {answer.status_code}"
    return words(answer.get_data(as_text=True))


def big(client, user_id, address):
    """The headline and the sentence under it."""
    sign_in(client, user_id)
    page = client.get(address).get_data(as_text=True)
    return [words(re.search(rf'<p class="{name}">(.*?)</p>', page, re.S)[1]).strip() for name in ("big", "say")]


@pytest.fixture
def seven(app, set_clock):
    """The website with nobody in league 7 yet: a test makes the league as large as it wants."""
    set_clock(2027, 4, 1, 10)
    return app.test_client()


# ── Who may see it, in every kind of league ──────────────────────────────────

@pytest.mark.parametrize("address", ["/", "/week/1", "/week/9"])
def test_everybody_in_the_league_and_nobody_else(season_app, address):
    client = season_app.test_client()
    assert client.get(f"/l/{RUNNING}{address}").status_code == 302              # not signed in
    for user, league, status in ((STRANGER, RUNNING, 404), (ALEX, EMPTY, 404), (1, RUNNING, 404),
                                 (ALEX, RUNNING, 200), (PRIYA, RUNNING, 200), (WATCHER, RUNNING, 200),
                                 (ALEX, FINISHED, 200), (PRIYA, FINISHED, 200), (WATCHER, FINISHED, 200)):
        sign_in(client, user)
        assert client.get(f"/l/{league}{address}").status_code == status, (user, league, address)


def test_an_empty_league(season_app):
    client = season_app.test_client()
    assert "The draft comes first" in read(client, NEWCOMER, f"/l/{EMPTY}/")
    assert "0 of 8 teams are in" in read(client, NEWCOMER, f"/l/{EMPTY}/")
    assert client.get(f"/l/{EMPTY}/week/1").status_code == 404
    db.query("""INSERT INTO drafts (id, league_id, kind, status, scheduled_at) VALUES (99, 3, 'real', 'lobby', '2027-05-20T18:00:00Z')""")
    assert "It is planned for Thu 20 May, 19:00." in read(client, NEWCOMER, f"/l/{EMPTY}/")
    db.query("UPDATE leagues SET status = 'active' WHERE id = 3")
    assert "No weeks yet" in read(client, NEWCOMER, f"/l/{EMPTY}/")


def test_a_matchup_of_another_league_or_week_does_not_exist(season_app):
    client = season_app.test_client()
    sign_in(client, ALEX)
    here = db.one("SELECT id FROM matchups WHERE league_id = 2 AND week_no = 6")["id"]
    there = db.one("SELECT id FROM matchups WHERE league_id = 1 AND week_no = 6")["id"]
    assert client.get(f"/l/2/week/6/{here}").status_code == 200
    for wrong in (f"6/{there}", f"5/{here}", f"77/{here}", "6/99999", "77"):
        assert client.get(f"/l/2/week/{wrong}").status_code == 404, wrong


# ── The realistic season ─────────────────────────────────────────────────────

def test_a_week_in_play(season_app):
    client = season_app.test_client()
    headline, more = big(client, ALEX, "/l/2/")
    assert headline == "You lead by 68.0 and are projected to win by 180.4"
    assert more == "Bluffing plays next, Sat 09:00."
    text = read(client, ALEX, "/l/2/")
    assert "6 of 10 series" in text and "Series left" in text and "Also this week" in text
    assert "Answer Meera's trade offer You get Canyon and Thanatos for Doran and Kanavi" in text
    assert re.search("Lined up (KRX )?Duro for Bluffing", text)                 # KRX stands where the picture would be


def test_the_other_side_reads_the_opposite(season_app):
    client = season_app.test_client()
    assert big(client, 4, "/l/2/")[0] == "68.0 behind and projected to lose by 180.4"        # Tom, their opponent
    matchup = db.one("SELECT id FROM matchups WHERE league_id = 2 AND week_no = 6 AND 200 IN (home_team_id, away_team_id)")["id"]
    assert big(client, PRIYA, f"/l/2/week/6/{matchup}")[0] == "Alex leads by 68.0 and is projected to win by 180.4"
    assert "trade offer" not in read(client, PRIYA, f"/l/2/week/6/{matchup}")                # that is for Alex to see


def test_the_next_week_while_rosters_are_still_locked(season_app):
    """On a Friday the lock of week 6 is on. Week 7 can't say yet that rosters are open, or that a move waits for its own unlock."""
    client = season_app.test_client()
    assert big(client, ALEX, "/l/2/week/7")[1].startswith("Rosters open again Sun 23:00 and lock Tue 23:00.")
    text = read(client, ALEX, "/l/2/week/7")
    assert "Happens when rosters open again, Sun 16 May, 23:00" in text


def test_before_the_lock(_season_files, season_tuesday):
    from tests.conftest import _website
    client = _website().test_client()
    assert big(client, ALEX, "/l/2/") == ["Projected to win by 53.5", "Rosters lock Tue 23:00. First series Wed 09:00."]
    text = read(client, ALEX, "/l/2/")
    assert "First up this week" in text and "Decided at the claim run, Tue 11 May, 21:00" in text


def test_times_are_in_the_readers_own_zone(season_app):
    client = season_app.test_client()
    db.query("UPDATE users SET time_zone = 'Asia/Seoul' WHERE id = 2")
    assert big(client, ALEX, "/l/2/")[1] == "Bluffing plays next, Sat 17:00."
    db.query("UPDATE users SET time_zone = 'America/Los_Angeles' WHERE id = 2")
    assert big(client, ALEX, "/l/2/")[1] == "Bluffing plays next, Sat 01:00."


def test_a_past_week_has_the_rosters_of_that_week(season_app):
    """Tom had Duro until week 5. Quantum came on Monday of week 6."""
    client = season_app.test_client()
    matchup = {row["week_no"]: row["id"] for row in db.query(
        "SELECT id, week_no FROM matchups WHERE league_id = 2 AND 202 IN (home_team_id, away_team_id)")}
    old, new = (read(client, WATCHER, f"/l/2/week/{week}/{matchup[week]}") for week in (5, 6))
    assert "Duro" in old and "Quantum" not in old
    assert "Quantum" in new
    assert "Your score would have beaten" in read(client, ALEX, "/l/2/week/5")


def test_the_slots_add_up_to_the_difference(season_app):
    text = read(season_app.test_client(), ALEX, "/l/2/week/5")
    part = text[text.index("Where you won it"):text.index("Other results")]
    numbers = [float(one.replace("\u2212", "-")) for one in re.findall(r"[+\u2212]\d+\.\d", part)]
    on_the_bands = [abs(float(one)) for one in re.findall(r"ahead by \+(\d+\.\d)", text)]
    assert on_the_bands == [abs(one) for one in numbers[:6]]                     # the same differences, twice on one page
    assert len(numbers) == 7 and sum(numbers[:6]) == pytest.approx(numbers[6], abs=.31)      # each one is rounded


def test_a_finished_season(season_app):
    client = season_app.test_client()
    text = read(client, ALEX, "/l/1/")
    assert "Tom won the league You finished 3rd in the table." in text
    assert "You won the league" in read(client, 4, "/l/1/")
    assert "Champion" in read(client, ALEX, "/l/1/week/9") or "Tom won the league" in read(client, ALEX, "/l/1/week/9")
    assert "You are not in the final" in read(client, ALEX, "/l/1/week/9")
    assert big(client, 4, "/l/1/week/9")[0] == "You won the league"


def test_the_imported_season_of_2026(app):
    """It was closed with two weeks still open, it has no champion, and its playoffs led nowhere."""
    client = app.test_client()
    text = read(client, ALEX, "/l/1/")
    assert "The season is over You finished 1st in the table." in text and "won the league" not in text
    assert "won the league" not in read(client, ALEX, "/l/1/fixtures") + read(client, ALEX, "/l/1/week/10")


def test_a_watcher_sees_all_matchups(season_app):
    text = read(season_app.test_client(), WATCHER, "/l/2/")
    assert "You have no team in this league, so here are all the matchups." in text
    assert "Alex leads by 68.0" in text and "Your line-up" not in text


def test_every_game_adds_up_to_the_stored_points(season):
    """What opens under a slot has to give the number on the slot, for players and for pro teams."""
    facts = week_facts.season(RUNNING, "2027-05-14T17:40:00Z")
    checked = 0
    for week in facts["weeks"][:6]:
        everybody = week_facts.line_ups(facts, week)
        for team in everybody:
            one = week_facts.side(facts, week, everybody, team)
            week_facts.add_games(facts, week, one)
            assert sum(slot["points"] or 0 for slot in one["slots"]) == pytest.approx(one["points"], abs=.02)
            for slot in one["slots"]:
                for player in slot["players"]:
                    total = sum(line["points"] for line in player["lines"])
                    assert total == pytest.approx(player["points"] or 0, abs=.05), (week["name"], player["name"])
                    checked += player["points"] is not None
    assert checked > 200


def test_only_the_games_he_played_for_this_team_are_listed(seven):
    """Chovy plays on Wednesday and Saturday, but was dropped in between."""
    make_league_of(2)
    game = {"Chovy": (5, 2, 7, 280, 1)}
    roster(LEAGUE, 700, Mid="Chovy")
    series("2027-04-07", "Gen.G", "T1", [game] * 2)
    series("2027-04-10", "Gen.G", "T1", [game] * 2)
    swap(LEAGUE, 700, "Chovy", "Zeka", "2027-04-09")
    for day in ("2027-04-07", "2027-04-10"):
        scoring.score_day(LEAGUE, day)
    facts = week_facts.season(LEAGUE, "2027-04-11T10:00:00Z")
    week = facts["weeks"][0]
    one = week_facts.side(facts, week, week_facts.line_ups(facts, week), 700)
    week_facts.add_games(facts, week, one)
    chovy = [player for slot in one["slots"] for player in slot["players"] if player["name"] == "Chovy"][0]
    assert len(chovy["lines"]) == 2 and sum(line["points"] for line in chovy["lines"]) == pytest.approx(chovy["points"], abs=.05)


# ── Leagues of other sizes ───────────────────────────────────────────────────

@pytest.mark.parametrize("teams", [2, 3, 5, 8, 13])
def test_any_number_of_teams(seven, set_clock, teams):
    make_league_of(teams, playoffs=2)
    play(1, by_strength(teams))
    set_clock(2027, 4, 14, 9)                                                    # Wednesday of week 2
    byes = 0
    for user in range(700, 700 + teams):
        sign_in(seven, user)
        for address in ("/", "/week/1", "/week/2", "/week/9"):
            page = seven.get(f"/l/7{address}")
            assert page.status_code == 200, (user, address)
            byes += address == "/week/1" and "You have a bye in week 1" in words(page.get_data(as_text=True))
    assert byes == teams % 2


def test_ties_and_zeros(seven):
    make_league_of(2)
    play(1, {700: 0, 701: 0})
    play(2, {700: 88.8, 701: 88.8})
    play(3, {700: 88.84, 701: 88.8})
    assert big(seven, 700, "/l/7/week/1")[0] == "A draw, 0.0 each"
    assert big(seven, 701, "/l/7/week/2")[0] == "A draw, 88.8 each"
    assert big(seven, 700, "/l/7/week/3")[0] == "You won by less than 0.1"
    assert big(seven, 701, "/l/7/week/3") == ["You lost by less than 0.1", "This is the result unless a correction comes in."]


def test_an_empty_slot_and_a_team_without_a_manager(seven, set_clock):
    make_league_of(2)
    set_clock(2027, 4, 7, 9)
    db.query("DELETE FROM league_members WHERE league_id = 7 AND user_id = 701")
    roster(LEAGUE, 700, day="2027-04-01", Mid="Chovy")
    headline, more = big(seven, 700, "/l/7/")
    assert headline == "Level, but projected to win by 59.8"
    assert more == "Chovy started Wed 09:00. That match is not counted yet. Team 701 has nobody left."
    text = read(seven, 700, "/l/7/")
    assert "Nobody" in text and "Team 701" in text


def test_provisional_until_every_series_is_counted(seven, set_clock):
    make_league_of(2)
    set_clock(2027, 4, 12, 9)                                                    # the Monday after week 1, nothing counted
    give_points(1, {700: 50, 701: 40})
    db.query("UPDATE pro_series SET state = 'finished', wins_a = 2 WHERE match_date = ? AND competition_id = 2", (match_day(1),))
    matchups.write_results(LEAGUE, match_day(1))
    headline, more = big(seven, 700, "/l/7/week/1")
    assert headline == "You lead by 10.0"
    assert more.startswith("Waiting for the results of")
    assert "Won" not in read(seven, 700, "/l/7/week/1").split("Where you are ahead")[0]


def test_the_page_moves_on_when_the_next_week_has_locked(seven, set_clock):
    make_league_of(2)
    set_clock(2027, 4, 12, 9)                                                    # Monday: week 1 waits for a result
    assert "Week 1 Provisional" in read(seven, 700, "/l/7/")
    set_clock(2027, 4, 14, 7)                                                    # Wednesday: week 2 has locked
    assert "Week 2 Locked" in read(seven, 700, "/l/7/")


def test_a_playoff_week_before_and_after_the_teams_are_known(seven, set_clock):
    make_league_of(5, playoffs=2, number_of_weeks=3)
    set_clock(2027, 4, 13, 9)
    assert "Nobody knows yet who plays in the final" in read(seven, 700, "/l/7/week/3")
    empty = db.one("SELECT id FROM matchups WHERE league_id = 7 AND kind = 'playoff'")["id"]
    assert "Nobody knows yet who plays in the final" in read(seven, 700, f"/l/7/week/3/{empty}")
    play(1, by_strength(5))
    play(2, by_strength(5))
    set_clock(2027, 4, 20, 9)
    assert "You are not in the final" in read(seven, 704, "/l/7/week/3")
    assert "Manager 701" in read(seven, 700, "/l/7/week/3")
    play(3, {700: 50, 701: 50, 702: 80, 703: 0, 704: 0})
    assert "Manager 700 won the league" in read(seven, 702, "/l/7/")             # level, and 700 was the better seed


def test_a_league_without_matchups(seven, set_clock):
    make_league_of(5, points=True)
    play(1, by_strength(5))
    set_clock(2027, 4, 14, 12)
    give_points(2, {700: 0, 701: 30, 702: 30, 703: 5, 704: 0})
    matchups.write_results(LEAGUE, match_day(2))
    text = read(seven, 702, "/l/7/")
    assert "You're level in 1st this week" in text
    assert "In the table: 10.0 behind Manager 701 and 10.0 ahead of Manager 700." in text
    assert "The matchups" not in text


def test_a_swap_in_the_middle_of_the_week_shows_both(seven, set_clock):
    """In a league that locks day by day a slot can have two holders in one week."""
    make_league_of(2, lock={"mode": "day"}, waivers={"mode": "rolling"})
    roster(LEAGUE, 700, day="2027-04-01", Mid="Chovy")
    swap(LEAGUE, 700, "Chovy", "Faker", "2027-04-08")
    db.query("UPDATE pro_series SET match_date = '2027-04-09', starts_at = '2027-04-09T08:00:00Z' WHERE id = "
             "(SELECT MIN(id) FROM pro_series WHERE competition_id = 2 AND match_date = '2027-04-14')")
    set_clock(2027, 4, 7, 6)
    text = read(seven, 700, "/l/7/week/1")
    assert "Faker" in text and "After Chovy" in text


def test_a_week_with_a_match_of_another_competition(seven, set_clock):
    """A league on MSI: other pro teams, a best of five, and people in Brazil."""
    make_league_of(3)
    db.query("""INSERT INTO competitions (id, code, year, split, name, region, kind, time_zone)
                VALUES (40, 'MSI', 2027, 'Main event', 'MSI 2027', 'International', 'international', 'America/Sao_Paulo')""")
    db.query("DELETE FROM league_competitions WHERE league_id = 7")
    db.query("INSERT INTO league_competitions (league_id, competition_id, position) VALUES (7, 40, 1)")
    db.query("""INSERT INTO pro_series (id, competition_id, team_a_id, team_b_id, best_of, starts_at, match_date)
                VALUES (4000, 40, 1, NULL, 5, '2027-04-08T00:00:00Z', '2027-04-07')""")
    set_clock(2027, 4, 7, 12)
    for address in ("/", "/week/1", "/matches", "/matches/4000", "/table", "/fixtures"):
        read(seven, 700, f"/l/7{address}")
    assert "MSI matches" in read(seven, 700, "/l/7/matches")
    assert "Every series is a best of five." in read(seven, 700, "/l/7/matches")


def test_the_other_matchups_fill_the_row_of_a_lonely_panel(season_app):
    client = season_app.test_client()
    read(client, ALEX, "/l/2/")
    assert 'class="panel wide3"' in client.get("/l/2/").get_data(as_text=True)                # two panels above them
    assert 'class="panel wide2"' in client.get("/l/2/week/5").get_data(as_text=True)          # only the slot by slot table


def test_a_long_team_name_gives_way_to_its_short_one():
    from blueprints.week import _short
    assert _short({"full_name": "KT Rolster", "name": "KT"}) == "KT"        # it ran into the number beside it on a phone
    assert _short({"full_name": "Gen.G", "name": "GEN"}) == "Gen.G"


def test_when_they_play_fits_beside_a_player(season_app):
    """A whole week ahead the dates of two matches ran into the player on the other side."""
    from blueprints.week import _when_they_play
    client = season_app.test_client()
    page = read(client, ALEX, f"/l/{RUNNING}/week/7")                              # next week
    beside = re.findall(r'<span class="sb nx">([^<]+)</span>', client.get(f"/l/{RUNNING}/week/7").text)
    assert beside and max(len(one) for one in beside) <= len("Wed 11:00, Sat 11:00") and "Rosters open again" in page
    with season_app.test_request_context():
        g.user = {"time_zone": "Europe/London"}
        three = [f"2027-06-0{day}T10:00:00Z" for day in (2, 4, 6)]
        assert _when_they_play(three) == "Wed, Fri, Sun" and _when_they_play(three[:2]) == "Wed 11:00, Fri 11:00"
        assert _when_they_play(three[:1]) == "Wed 2 Jun, 11:00" and _when_they_play([]) == ""


def state_words(client, address):
    """What the little line above the headline says, and the states in a list of weeks."""
    sign_in(client, ALEX)
    page = client.get(address).get_data(as_text=True)
    return [word for word in ("Open", "Upcoming") if re.search(rf">\s*{word}\s*<", page)]


def test_next_week_is_not_open_while_rosters_are_locked(season_app):
    """It is Friday of week 6. Nobody can change anything for week 7 yet, so the word Open would promise too much."""
    client = season_app.test_client()
    for address in ("/l/2/week/7", "/l/2/manage/weeks"):
        assert state_words(client, address) == ["Upcoming"], address


def test_a_week_is_open_when_rosters_are(season_tuesday):
    from tests.conftest import _website
    client = _website().test_client()
    for address in ("/l/2/week/6", "/l/2/manage/weeks"):
        assert state_words(client, address) == ["Open"], address
