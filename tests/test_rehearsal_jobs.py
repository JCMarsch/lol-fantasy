"""A season from an empty server to a champion in which nothing is done by hand: people sign up with the link, the
scheduled jobs fetch, score, close and settle, and the results come as Leaguepedia and Oracle's Elixir write them.

On the way Leaguepedia is down for days, the server loses power in the middle of a claim run and stays away for two
days, a statistic is corrected late, and the whole site moves to a new disk with a backup. The points, the table and
the rosters are worked out again from the invented season (tests/pro_season.py), and every message is counted.
"""

import io
import os
import re
import subprocess
import sys

import pytest

from database import connection as db
from database import moves as moves_stored
from database import site
from services import notify
from tests.pro_season import ORACLE_LABEL, PAGE, ProSeason
from tests.rehearsal import PASSWORD, SITE
from tests.rehearsal_jobs import OurBook, Site, inbox, same_messages
from tests.test_moves import PowerCut
from tests.test_rehearsal import (ask_for, by_role, compare_scores, compare_table, final_of, finish_setup, free_player, name,
                                  offer, open_everything, our_results, shown_order)

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SEED = int(os.environ.get("REHEARSAL_SEED", 1))           # another number is another season
NEW_PEOPLE = {"Ben": "Asia/Seoul", "Cem": "Europe/Berlin", "Dee": "Europe/London", "Eli": "America/New_York", "Fay": "Europe/London"}


# ── Before the season ────────────────────────────────────────────────────────

def set_up_the_competition(world):
    """The site admin says what there is and where it comes from, and presses the button. Returns its number."""
    boss = world.boss
    boss.sign_in().open("/site/competitions")
    boss.send("/site/competitions", name="LCK 2027 Rounds 1-2", code="LCK", year="2027", split="Rounds 1-2", region="Korea",
              starts_on="2027-06-02", ends_on="2027-07-25")
    page = boss.path
    boss.send("/site/labels", source="leaguepedia", label=PAGE)
    boss.open(page).send("/fetch")                       # the first time nobody is known yet
    world.wait_for_the_button()
    assert "60 names to match" in boss.open("/site/").text()
    assert "60 added" in boss.open("/site/names").send("/names/all", do="new").text()
    boss.open(page).send("/fetch")
    world.wait_for_the_button()
    assert "80 new matches" in boss.open("/site/jobs").text()
    return int(page.rsplit("/", 1)[1])


def make_the_league(world, competition_id):
    """Returns the link for the others."""
    boss = world.boss
    boss.open("/leagues/new").send("/leagues/new", name="The Rehearsal", team_name="Ana's Team", teams=6,
                                   competition_id=competition_id, draft_day="2027-05-30", draft_time="18:00")
    world.league_id = int(boss.path.split("/")[2])
    return re.search(r"https?://[^<]+(/join/[\w-]+)", boss.page)[1]


def sign_up(world, name, link, time_zone):
    """From the link in the group chat to a team in the league, without any help."""
    person = world.person(name)
    assert "You have an invite" in person.open(link).text() and "The Rehearsal" not in person.text()
    person.open(link + "/account").send("/account", display_name=name, username=name.lower(), password=PASSWORD,
                                        password_again=PASSWORD, time_zone=time_zone)
    assert "One more step and you're in." in person.text() and "The Rehearsal" in person.text()
    person.send(link, team_name=f"{name}'s Team")
    assert "You're in" in person.text()
    return person


def draft_them(world, book, teams, away):
    """Everybody is in the room but one, who has left no list."""
    league_id, boss = world.league_id, world.boss
    present = {team_id: person for team_id, person in teams.items() if person is not away}
    for person in present.values():
        person.open(f"/l/{league_id}/draft").room()
    assert boss.room("admin/start")["ok"]
    world.draft_everything(present, absent=[team_id for team_id in teams if team_id not in present])
    state = boss.room()
    assert state["status"] == "complete" and len(state["picks"]) == 42
    book.drafted(state["picks"])
    return state


# ── The messages ─────────────────────────────────────────────────────────────

def expect_results(world, book, teams, week_no, what="Final result", only=None):
    """What both managers of every matchup of this week should have been told, from our own sums."""
    week = db.one("SELECT * FROM fantasy_weeks WHERE league_id = ? AND week_no = ?", (world.league_id, week_no))
    names = {row["id"]: row["name"] for row in db.query("SELECT * FROM fantasy_teams WHERE league_id = ?", (world.league_id,))}
    for matchup in db.query("SELECT * FROM matchups WHERE league_id = ? AND week_no = ?", (world.league_id, week_no)):
        if only and matchup["id"] != only:
            continue
        sides = matchup["home_team_id"], matchup["away_team_id"]
        points = {team_id: book.week_points(team_id, week) for team_id in sides}
        for team_id, other in (sides, sides[::-1]):
            result = "won" if points[team_id] > points[other] else "lost"
            world.expect([teams[team_id]], f"{what}, {week['label']}. You {result} against {names[other]}, "
                                           f"{points[team_id]:.1f} to {points[other]:.1f}.", kind="week")


def compare_messages(world):
    """Everybody has what they should have, once, and every message leads to a page that opens."""
    for person in world.people:
        found = inbox(person)
        assert same_messages([text for _, text in found], world.expected[person.name]), (
            person.name, sorted(text for _, text in found), sorted(world.expected[person.name]))
    return sum(len(texts) for texts in world.expected.values())


# ── What people do ───────────────────────────────────────────────────────────

def claim(world, book, teams, order, people, item, role, word, run_at):
    """These people want the same player, each for their own one in that role. The first in the waiver order gets him."""
    team_of = {person.name: team_id for team_id, person in teams.items()}
    drops = {person.name: by_role(book, team_of[person.name], role) for person in people}
    for person in reversed(people):
        ask_for(person, world.league_id, item, drops[person.name])
    world.wait_until(run_at, step_hours=.5)
    settle_claim(world, book, team_of, order, drops, people, item, word)


def settle_claim(world, book, team_of, order, drops, people, item, word):
    """The claims have just been settled: what our own books and the two inboxes should say."""
    winner, loser = sorted(people, key=lambda person: order.index(person.name))
    book.change(team_of[winner.name], [drops[winner.name]], [item])
    world.expect([winner], f"{name(item)} is on your team now. {name(drops[winner.name])} has left it.")
    world.expect([loser], f"Your {word} for {name(item)} failed. {winner.name} got {name(item)} first. "
                          f"You still have {name(drops[loser.name])}.")
    order.remove(winner.name)
    order.append(winner.name)


def agree(world, book, teams, one, other, role):
    """Two managers agree to swap their players in this role. The others may object for a day. Returns the address."""
    team_of = {person.name: team_id for team_id, person in teams.items()}
    gives, gets = (by_role(book, team_of[person.name], role) for person in (one, other))
    address = offer(one, world.league_id, team_of[other.name], gives, gets)
    world.expect([other], f"{one.name} offers you a trade.")
    other.open(address).send("/answer", yes=1)
    world.expect([one], f"{other.name} accepted your trade.")
    world.expect([person for person in teams.values() if person not in (one, other)],
                 "A trade has been agreed. You can object until it goes through.")
    return address


def swap(world, book, teams, one, other, role):
    """The trade has gone through at this moment."""
    team_of = {person.name: team_id for team_id, person in teams.items()}
    gives, gets = (by_role(book, team_of[person.name], role) for person in (one, other))
    book.change(team_of[one.name], [gives], [gets])
    book.change(team_of[other.name], [gets], [gives])
    world.expect([one, other], "Your trade has gone through.")


def upload_the_file(world, tmp_path, competition_id):
    """The manual route, from the file as it is to be downloaded to points: three times the same file, because the site
    asks first which competition it is and who everybody is."""
    boss = world.boss
    path = world.season.oracle_file(tmp_path / "2027_match_data.csv", world.now)

    def upload():
        with open(path, "rb") as f:
            boss.open("/site/competitions").send("/site/upload", files={"file": (io.BytesIO(f.read()), "2027_match_data.csv")})
        world.wait_for_the_button()                      # the points come after the page
        return boss.text()
    assert "none of its competitions is known here" in upload()
    boss.open(f"/site/competitions/{competition_id}").send("/site/labels", source="oracle", label=ORACLE_LABEL)
    assert "60 names to match" in upload()
    assert "59 matched" in boss.open("/site/names").send("/names/all", do="same").text()
    waiting = boss.open("/site/names")
    sooper = db.one("SELECT id FROM pro_teams WHERE name = 'DN SOOPers'")["id"]
    assert "DN Freecs is matched" in waiting.send("/site/names", **{"is": sooper}).text()
    said = upload()
    assert "names to match" not in said and re.search(r"\b[1-9]\d* new games", said), said
    assert "0 new games, 0 changed" in upload()


def lose_power_in_the_claim_run(world, monkeypatch):
    """Everything has been settled but not saved yet when the server stops."""
    def cut(*details):
        raise PowerCut
    with monkeypatch.context() as patch:
        patch.setattr(moves_stored, "claim_runs_done", cut)
        with pytest.raises(PowerCut):
            world.wait_until("2027-06-22T20:00:00Z")
    assert site.last_run("league_work")["status"] == "running"


def turn_a_result_round(world, book, week_no):
    """The loser of a matchup of this week gets the kills they were short of. Returns the matchup."""
    week = db.one("SELECT * FROM fantasy_weeks WHERE league_id = ? AND week_no = ?", (world.league_id, week_no))
    matchup = db.one("SELECT * FROM matchups WHERE league_id = ? AND week_no = ? ORDER BY id LIMIT 1", (world.league_id, week_no))
    sides = [matchup["home_team_id"], matchup["away_team_id"]]
    loser, winner = sorted(sides, key=lambda team_id: book.week_points(team_id, week))
    short_of = book.week_points(winner, week) - book.week_points(loser, week)
    item, day = next((item, day) for day in book.played_days() if week["starts_on"] <= day <= week["ends_on"]
                     for item in sorted(book.roster(loser, day)) if item[0] == "player" and book.points_of(item, day) is not None)
    world.season.add_kills(book.names[item], day, int(short_of) + 1)         # each is worth two points at least
    assert book.week_points(loser, week) > book.week_points(winner, week)
    return matchup["id"]


# ── A new disk ───────────────────────────────────────────────────────────────

def move_to_a_new_disk(world, monkeypatch, folder, night):
    """The site admin has downloaded a backup, and puts it into an empty folder as the note in the zip says."""
    boss = world.boss
    address = re.search(rf'href="(/site/backups/rifty-{night}-\d+\.db)"', boss.open("/site/backups").page)[1]
    answer = boss.browser.get(address, base_url=SITE)
    folder.mkdir()
    (folder / "download.zip").write_bytes(answer.data)
    done = subprocess.run([sys.executable, "scripts/restore_backup.py", str(folder / "download.zip"), "--yes"], cwd=PROJECT,
                          env={**os.environ, "DATABASE_PATH": str(folder / "rifty.db")}, capture_output=True, text=True)
    assert done.returncode == 0 and done.stdout.startswith("Done."), done.stdout + done.stderr
    monkeypatch.setenv("DATABASE_PATH", str(folder / "rifty.db"))
    world.start_server()


def what_everybody_sees(world):
    """{(who, address): the words on the page}"""
    league = f"/l/{world.league_id}"
    addresses = [league + path for path in ("/", "/table", "/fixtures", "/fixtures?view=results", "/matches", "/rules", "/history",
                                            "/moves", "/week/2", "/week/5")]
    return {(person.name, address): person.open(address).text() for person in world.people for address in addresses}


# ── The season ───────────────────────────────────────────────────────────────

def test_a_season_that_runs_by_itself(tmp_path, monkeypatch):
    emails = []
    monkeypatch.setenv("GMAIL_USER", "rifty@example.com")
    monkeypatch.setenv("GMAIL_PASSWORD", "nothing is ever sent in the tests")
    monkeypatch.setattr(notify, "_post", lambda address, text: emails.append((address, text)))

    season = ProSeason("2027-06-02", weeks=8, seed=SEED)
    world = Site(tmp_path / "rifty.db", monkeypatch, season, boss="Ana", seed=SEED)
    ana = world.boss
    competition_id = set_up_the_competition(world)
    link = make_the_league(world, competition_id)
    league_id = world.league_id
    ben, cem, dee, eli, fay = (sign_up(world, *one[:1], link, one[1]) for one in NEW_PEOPLE.items())
    others = [ben, cem, dee, eli, fay]
    rows = db.query("SELECT * FROM league_members WHERE league_id = ?", (league_id,))
    ids = {row["display_name"]: row["id"] for row in db.query("SELECT * FROM users")}
    teams = {row["fantasy_team_id"]: person for person in world.people for row in rows if row["user_id"] == ids[person.name]}
    team_of = {person.name: team_id for team_id, person in teams.items()}
    names = {("player", row["id"]): row["name"] for row in db.query("SELECT * FROM players")}
    names.update({("team", row["id"]): row["name"] for row in db.query("SELECT * FROM pro_teams")})
    book = OurBook(world, competition_id, names)

    # Dee wants every message by email too, and Eli doesn't care who won.
    everything = {kind: 1 for kind in notify.KINDS}
    dee.open("/me").send("/me/messages", wants_email=1, email="dee@example.com", **everything)
    eli.open("/me").send("/me/messages", **{**everything, "week": []})
    world.quiet.add(("Eli", "week"))

    # The draft is an hour later than planned. Everybody reads it in their own time.
    ana.open(f"/l/{league_id}/manage/date").send("/manage/date", draft_day="2027-05-30", draft_time="19:00")
    for person, text in ((ben, "Mon 31 May, 03:00"), (cem, "Sun 30 May, 20:00"), (dee, "Sun 30 May, 19:00"),
                         (eli, "Sun 30 May, 14:00"), (fay, "Sun 30 May, 19:00")):
        world.expect([person], f"The draft is on {text}.")
    finish_setup(ana, league_id)
    world.expect(others, "The setup is done. The draft can start.")
    world.wait_until("2027-05-30T18:00:00Z", step_hours=12)
    state = draft_them(world, book, teams, away=fay)
    for _ in range(2):                                   # after two missed turns the site drafts for them quickly
        world.expect([fay], "It's your turn in the draft.")
    if teams[state["order"][0]] is not fay:              # whoever is first hears only that it is their turn
        world.expect([fay], "The draft has started.")

    # Week 1.
    world.wait_until("2027-06-07T12:00:00Z")
    table = compare_table(world, book, ana, teams)
    expect_results(world, book, teams, 1)
    compare_messages(world)
    assert world.is_healthy()

    # Week 2. Ana adds somebody, and two want the one they let go. The claim run decides on Tuesday evening.
    wanted, dropped = free_player(book, teams, "Mid"), by_role(book, team_of["Ana"], "Mid")
    ask_for(ana, league_id, wanted, dropped)
    book.change(team_of["Ana"], [dropped], [wanted])
    order = [teams[team_id].name for team_id, _, _ in reversed(table)]
    claim(world, book, teams, order, [ben, cem], dropped, "Mid", "claim", run_at="2027-06-08T20:30:00Z")
    # While rosters are locked, two ask for the same player. One gets them when rosters open.
    world.wait_until("2027-06-10T12:00:00Z")
    claim(world, book, teams, order, [dee, eli], free_player(book, teams, "Top"), "Top", "move", run_at="2027-06-13T22:00:00Z")
    expect_results(world, book, teams, 2)
    world.wait_until("2027-06-14T10:00:00Z")
    compare_messages(world)
    compare_scores(world, book, teams)

    # Week 3. A trade goes through on Monday evening. Then Leaguepedia can't be reached from Thursday to Monday.
    agree(world, book, teams, ana, ben, "Support")
    world.wait_until("2027-06-15T12:00:00Z")
    swap(world, book, teams, ana, ben, "Support")
    world.wait_until("2027-06-17T06:00:00Z")
    world.wiki.is_down = True
    world.wait_until("2027-06-20T20:00:00Z")
    assert "Results: the last run had a problem" in ana.open("/site/").text()
    assert "Leaguepedia could not be reached" in ana.open("/site/jobs").text()
    upload_the_file(world, tmp_path, competition_id)
    world.wait_until("2027-06-21T06:00:00Z")
    table = compare_table(world, book, ana, teams)       # from the file alone
    expect_results(world, book, teams, 3)
    compare_messages(world)
    world.wiki.is_down = False
    asked = world.wiki.asked
    world.wait_until("2027-06-21T20:30:00Z")
    assert world.wiki.asked > asked
    compare_scores(world, book, teams)                   # both sources have the same games, and they count once
    compare_table(world, book, ana, teams)
    compare_messages(world)

    # Week 4. The claim run on Tuesday and the trade are due when the server loses power, in the middle of the run.
    # It comes back two days later. The week has begun, so both wait until rosters open again.
    agree(world, book, teams, dee, eli, "ADC")
    gone = by_role(book, team_of["Fay"], "Jungle")
    fay.open(f"/l/{league_id}/moves/new?drop={gone[0]}-{gone[1]}").send("/moves")
    book.change(team_of["Fay"], [gone])
    drops = {person.name: by_role(book, team_of[person.name], "Jungle") for person in (ben, cem)}
    for person in (ben, cem):
        ask_for(person, league_id, gone, drops[person.name])
    world.wait_until("2027-06-22T19:30:00Z")
    lose_power_in_the_claim_run(world, monkeypatch)
    world.set_clock("2027-06-24T20:05:00Z")
    world.start_server()
    world.jobs()
    assert world.is_healthy()
    compare_scores(world, book, teams)                   # two days of matches at once, and nobody has moved
    assert "Claim, settled Mon 28 Jun, 07:00" in ben.open(f"/l/{league_id}/moves").text()          # in Seoul
    assert "Goes through Sun 27 Jun, 23:00" in dee.open(f"/l/{league_id}/moves").text()
    compare_messages(world)
    world.wait_until("2027-06-27T21:00:00Z")
    assert world.is_healthy()
    expect_results(world, book, teams, 4)
    table = compare_table(world, book, ana, teams)
    world.wait_until("2027-06-27T22:00:00Z")
    swap(world, book, teams, dee, eli, "ADC")
    order = [teams[team_id].name for team_id, _, _ in reversed(table)]
    settle_claim(world, book, team_of, order, drops, [ben, cem], gone, "claim")
    compare_messages(world)

    # Week 5. Leaguepedia corrects a line of week 2, and the other team has won after all.
    world.wait_until("2027-06-29T09:00:00Z")
    turned = turn_a_result_round(world, book, 2)
    world.wait_until("2027-06-30T12:00:00Z")
    expect_results(world, book, teams, 2, "Corrected result", only=turned)
    compare_messages(world)
    ben.open(f"/l/{league_id}/your-team").send("/your-team", team_name="Smite Club")
    world.wait_until("2027-07-06T12:00:00Z")
    expect_results(world, book, teams, 5)
    compare_messages(world)
    compare_scores(world, book, teams)
    table = compare_table(world, book, ana, teams)
    assert emails == [("dee@example.com", text) for _, text in reversed(inbox(dee))]        # each one once, like the inbox

    # Week 6. The disk is lost. The site starts on a new one with the backup of Sunday night, before the end of week 5.
    def week_5():
        return db.one("SELECT * FROM fantasy_weeks WHERE league_id = ? AND week_no = 5", (league_id,))
    before = what_everybody_sees(world)
    move_to_a_new_disk(world, monkeypatch, tmp_path / "new disk", night="20270704")
    assert not week_5()["finalised_at"]                  # on the copy the week is still going on
    world.jobs()                                         # and one round of the jobs catches up
    assert week_5()["finalised_at"]
    after = what_everybody_sees(world)
    for person, address in before:
        assert after[person, address] == before[person, address], (person, address)
    compare_scores(world, book, teams)
    assert compare_table(world, book, ana, teams) == table
    compare_messages(world)

    # The playoffs, on the new disk.
    world.wait_until("2027-07-12T12:00:00Z")
    expect_results(world, book, teams, 6)
    first_four = [team_id for team_id, _, _ in compare_table(world, book, ana, teams)][:4]
    semis = db.query("SELECT * FROM matchups WHERE league_id = ? AND kind = 'playoff' AND round_no = 1", (league_id,))
    assert {frozenset((row["home_team_id"], row["away_team_id"])) for row in semis} == {
        frozenset((first_four[0], first_four[3])), frozenset((first_four[1], first_four[2]))}
    world.wait_until("2027-07-19T12:00:00Z")
    expect_results(world, book, teams, 7)
    world.wait_until("2027-07-26T12:00:00Z")
    expect_results(world, book, teams, 8)
    compare_messages(world)
    assert compare_scores(world, book, teams) > 300
    results = our_results(world, book, "playoff")
    assert len(results) == 3 and set(results[2][:2]) == {results[0][4], results[1][4]}

    # Ana closes the season with the winner of the final. After that the jobs have nothing left to do.
    champion = results[2][4]
    ana.open(f"/l/{league_id}/manage/close").send("/manage/close", sure=1)
    world.expect(others, "The Rehearsal is over for this season.")
    league = db.one("SELECT * FROM leagues WHERE id = ?", (league_id,))
    assert (league["status"], league["champion_team_id"]) == ("complete", champion)
    asked = world.wiki.asked
    world.wait_until("2027-07-28T12:00:00Z", step_hours=6)
    assert world.wiki.asked == asked and world.is_healthy()
    compare_messages(world)
    for person in world.people:
        for address, _ in inbox(person):
            person.open(address)                         # every message leads to a page that opens, and is read then
        assert "Nothing new." in person.open("/inbox").text()
        open_everything(person, league_id)
