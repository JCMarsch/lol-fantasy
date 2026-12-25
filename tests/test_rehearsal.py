"""Whole seasons through the website, from "Create a league" to "Start next season", with everybody in their own
browser. Afterwards every score, every result, the table and the rosters are worked out again without the app's
code (tests/rehearsal.py) and compared."""

import re

from database import connection as db
from services import matchups, moves, rosters, scoring
from tests.rehearsal import AUTUMN, SPRING, Book, Person, World

PEOPLE = ["Ana", "Ben", "Cem", "Dee", "Eli", "Fay"]      # Ana runs the league. Fay can't make it to the draft


# ── Steps that every season has ──────────────────────────────────────────────

def create_and_fill(world, names, **answers):
    """The first one makes the league, the others join with the link. Returns {team id: person}."""
    people = [Person(world, name) for name in names]
    boss = people[0].sign_in("/leagues/new")
    assert "Which competition?" in boss.text()
    boss.send("/leagues/new", name="The Rehearsal", team_name=f"{names[0]}'s Team", teams=len(names), **answers)
    assert re.fullmatch(r"/l/\d+/manage/invites", boss.path), boss.text()
    world.league_id = int(boss.path.split("/")[2])
    link = re.search(r"https?://[^<]+/join/([\w-]+)", boss.page)[1]
    for person in people[1:]:
        person.sign_in(f"/join/{link}")
        assert "Name your team" in person.text() and "The Rehearsal" in person.text()
        person.send(f"/join/{link}", team_name=f"{person.name}'s Team")
        assert "You're in" in person.text()
    rows = db.query("SELECT * FROM league_members WHERE league_id = ?", (world.league_id,))
    return {row["fantasy_team_id"]: person for person in people for row in rows if row["user_id"] == person.id}


def finish_setup(boss, league_id):
    boss.open(f"/l/{league_id}/manage/")
    assert "Everything" in boss.text() or "Every team has a manager" in boss.text()
    boss.send("/manage/start")
    assert "The draft comes next" in boss.text()


def open_everything(person, league_id):
    """Every page a member can reach from the tabs opens, and some of the matchups, matches and trades."""
    person.open(f"/l/{league_id}/")
    seen = set()
    for path in ("/", "/table", "/table?as=projected", "/fixtures", "/fixtures?view=results", "/matches", "/rules",
                 "/history", "/moves"):
        person.open(f"/l/{league_id}{path}")
        seen |= set(re.findall(rf'href="(/l/{league_id}/(?:week|trades|matches)/[\d/]+)"', person.page))
    for path in person.world.random.sample(sorted(seen), min(len(seen), 5)):
        person.open(path)


# ── Our own sums against the site's ──────────────────────────────────────────

def compare_scores(world, book, teams):
    """Every score of every day and team, and who was on which roster that day."""
    days = [row["match_date"] for row in db.query("""SELECT DISTINCT match_date FROM pro_series
                                                     WHERE competition_id = ? AND state = 'finished' ORDER BY 1""", (book.competition,))]
    compared = 0
    for day in days:
        stored = {}
        for row in db.query("SELECT * FROM scores WHERE league_id = ? AND match_date = ?", (world.league_id, day)):
            stored[row["fantasy_team_id"], rosters._item_of(row)] = row["points"]
        ours = {}
        for team_id in teams:
            for item in book.roster(team_id, day):
                points = book.points_of(item, day)
                if points is not None:
                    ours[team_id, item] = points
        assert stored.keys() == ours.keys(), day
        for key in ours:
            assert abs(stored[key] - ours[key]) < 0.011, (day, key)
            compared += 1
    for team_id in teams:
        now = {rosters._item_of(row) for row in db.query("SELECT * FROM roster_now WHERE league_id = ? AND fantasy_team_id = ?",
                                                         (world.league_id, team_id))}
        assert now == book.roster(team_id)
    return compared


def our_results(world, book, kind):
    """[(home, away, home points, away points, winner)] of the closed weeks, from our own points."""
    found = []
    for week in db.query("SELECT * FROM fantasy_weeks WHERE league_id = ? AND finalised_at IS NOT NULL ORDER BY week_no",
                         (world.league_id,)):
        for row in db.query("SELECT * FROM matchups WHERE league_id = ? AND week_no = ? AND kind = ?",
                            (world.league_id, week["week_no"], kind)):
            home, away = (book.week_points(row[side], week) for side in ("home_team_id", "away_team_id"))
            assert abs(row["home_points"] - home) < 0.1 and abs(row["away_points"] - away) < 0.1
            assert abs(home - away) > 0.2, "too close to compare, choose another seed"
            winner = row["home_team_id"] if home > away else row["away_team_id"]
            assert row["winner_team_id"] == winner and row["is_final"]
            found.append((row["home_team_id"], row["away_team_id"], home, away, winner))
    return found


def our_table(teams, results):
    """[(team, won, lost)], best first: the share of wins, then points per matchup."""
    lines = []
    for team in teams:
        mine = [one for one in results if team in one[:2]]
        won = sum(one[4] == team for one in mine)
        points = sum(one[2] if one[0] == team else one[3] for one in mine)
        lines.append((won / len(mine), points / len(mine), team, won, len(mine) - won))
    return [(team, won, lost) for _, _, team, won, lost in sorted(lines, reverse=True)]


def compare_table(world, book, person, teams):
    """The table, in the database's words and on the page."""
    ours = our_table(teams, our_results(world, book, "regular"))
    assert [(row["team_id"], row["won"], row["lost"]) for row in matchups.standings(world.league_id)] == ours
    text = person.open(f"/l/{world.league_id}/table").text()
    places = [text.index(f"{teams[team].name}'s Team") for team, _, _ in ours]
    assert places == sorted(places)
    assert re.findall(r"(\d+)–(\d+)", text)[:len(ours)] == [(str(won), str(lost)) for _, won, lost in ours]
    return ours


def final_of(league_id):
    return db.one("SELECT * FROM matchups WHERE league_id = ? AND kind = 'playoff' ORDER BY round_no DESC LIMIT 1", (league_id,))


# ── Finding somebody ─────────────────────────────────────────────────────────

def role_of(item):
    kind, number = item
    return "Team" if kind == "team" else db.one("SELECT role FROM competition_players WHERE player_id = ? AND competition_id = ?",
                                                (number, SPRING))["role"]


def by_role(book, team_id, role):
    return next(item for item in sorted(book.roster(team_id)) if role_of(item) == role)


def free_player(book, teams, role):
    owned = set().union(*(book.roster(team_id) for team_id in teams))
    return next(item for item in (("player", row["player_id"]) for row in db.query(
        "SELECT player_id FROM competition_players WHERE competition_id = ? AND role = ? ORDER BY player_id", (SPRING, role)))
        if item not in owned)


def name(item):
    table = "players" if item[0] == "player" else "pro_teams"
    return db.one(f"SELECT name FROM {table} WHERE id = ?", (item[1],))["name"]


def code(item):
    return f"{item[0]}-{item[1]}"


def shown_order(person, league_id):
    """The managers in the waiver order, as somebody reads it who is not part of what we look at."""
    text = re.search(r"Waiver order.*", person.open(f"/l/{league_id}/moves").text())[0]
    return sorted((one for one in PEOPLE if one in text), key=text.index)


def ask_for(person, league_id, add, drop):
    person.open(f"/l/{league_id}/moves/new?add={code(add)}").send("/moves", drop=code(drop))
    return person.text()


def offer(person, league_id, other_id, gives, gets):
    """Returns the address of the trade."""
    person.open(f"/l/{league_id}/trades/new").send("/trades/new", **{"with": other_id})
    person.send("/trades", give=code(gives), get=code(gets), note="Fair?")
    return re.search(rf"/l/{league_id}/trades/\d+", person.path + person.page)[0]


# ── Six managers, everything that can happen ─────────────────────────────────

def test_a_season_of_six(tmp_path, monkeypatch):
    world = World(tmp_path / "rehearsal.db", monkeypatch, PEOPLE)
    teams = create_and_fill(world, PEOPLE, competition_id=SPRING, draft_day="2027-05-30", draft_time="19:00")
    team_of = {person.name: team_id for team_id, person in teams.items()}
    ana, ben, cem, dee, eli, fay = (teams[team_of[who]] for who in PEOPLE)
    league_id, book = world.league_id, Book(world)
    for person in teams.values():
        open_everything(person, league_id)

    # Fay can't come. They leave a list and say so.
    fay.open(f"/l/{league_id}/draft")
    wishes = [["player", 32], ["player", 10], ["team", 3]]
    fay.room("queue", items=wishes, before=[])
    fay.room("autopick", on=True)

    # The draft.
    finish_setup(ana, league_id)
    world.set_clock("2027-05-30T18:00:00Z")
    present = {team_id: person for team_id, person in teams.items() if person is not fay}
    for person in present.values():
        person.open(f"/l/{league_id}/draft")
    state = ana.room("admin/start")["state"]
    assert len(state["order"]) == 42 and state["status"] == "running"
    waited = world.draft_everything(present, absent=[team_of["Fay"]])
    assert len(waited) == 7 and min(waited) >= 10        # never faster than ten seconds, not even for somebody away
    state = ana.room()
    assert state["status"] == "complete" and len({tuple(pick["item"]) for pick in state["picks"]}) == 42
    taken_before = {tuple(pick["item"]) for pick in state["picks"] if pick["turn"] < state["order"].index(team_of["Fay"]) + 1}
    first_of_fay = next(tuple(pick["item"]) for pick in state["picks"] if pick["team"] == team_of["Fay"])
    assert first_of_fay == next(tuple(item) for item in wishes if tuple(item) not in taken_before)
    book.drafted(state["picks"])
    assert [len(book.roster(team_id)) for team_id in teams] == [7] * 6
    weeks_drawn = db.query("SELECT week_no, kind, COUNT(*) AS pairs FROM matchups WHERE league_id = ? GROUP BY 1, 2", (league_id,))
    assert [(row["kind"], row["pairs"]) for row in weeks_drawn] == [("regular", 3)] * 6 + [("playoff", 2), ("playoff", 1)]
    for person in teams.values():
        open_everything(person, league_id)

    # Week 1 is played. On Monday of week 2 rosters are open: Ana adds a free player at once.
    world.wait_until("2027-06-07T12:00:00Z")
    assert "Week 1" in ana.open(f"/l/{league_id}/week/1").text()
    table = compare_table(world, book, ana, teams)
    wanted, dropped = free_player(book, teams, "Mid"), by_role(book, team_of["Ana"], "Mid")
    assert f"{name(wanted)} is on your team now. {name(dropped)} has left it." in ask_for(ana, league_id, wanted, dropped)
    book.change(team_of["Ana"], [dropped], [wanted])

    # Two claims for the one who was dropped. The waiver order decides on Tuesday evening.
    drops = {who: by_role(book, team_of[who], "Mid") for who in ("Ben", "Cem")}
    for person in (cem, ben):
        assert f"Your claim for {name(dropped)} is in" in ask_for(person, league_id, dropped, drops[person.name])
    assert name(drops["Ben"]) not in cem.open(f"/l/{league_id}/moves").text()          # nobody sees the other's claim
    waiver_order = [teams[team_id].name for team_id, _, _ in reversed(table)]          # the last of the table is first
    waiver_order.remove("Ana")
    waiver_order.append("Ana")                                                         # they have just had a turn
    assert [one for one in shown_order(fay, league_id) if one != "Fay"] == [one for one in waiver_order if one != "Fay"]
    first = min(("Ben", "Cem"), key=waiver_order.index)
    second = "Cem" if first == "Ben" else "Ben"
    world.wait_until("2027-06-08T20:30:00Z", step_hours=.5)
    book.change(team_of[first], [drops[first]], [dropped])
    assert f"{first} got {name(dropped)} first" in teams[team_of[second]].open(f"/l/{league_id}/moves").text()

    # Thursday: rosters are locked. What Dee and Eli ask for waits, and one of them gets it when rosters open.
    world.wait_until("2027-06-10T12:00:00Z")
    locked_out = free_player(book, teams, "Top")
    for person in (dee, eli):
        assert "It is tried when rosters open" in ask_for(person, league_id, locked_out, by_role(book, team_of[person.name], "Top"))
    lucky = min(("Dee", "Eli"), key=waiver_order.index)
    before = {who: by_role(book, team_of[who], "Top") for who in ("Dee", "Eli")}
    world.wait_until("2027-06-13T22:00:00Z")
    book.change(team_of[lucky], [before[lucky]], [locked_out])

    # Week 3. Ana and Ben trade, and a day later it goes through. Three objections stop Cem and Dee.
    world.wait_until("2027-06-14T10:00:00Z")
    gives, gets = by_role(book, team_of["Ana"], "Support"), by_role(book, team_of["Ben"], "Support")
    address = offer(ana, league_id, team_of["Ben"], gives, gets)
    assert cem.browser.get(address, base_url="https://rifty.test").status_code == 404  # still between the two of them
    ben.open(address).send("/answer", yes=1)
    bad_gives, bad_gets = by_role(book, team_of["Cem"], "ADC"), by_role(book, team_of["Dee"], "ADC")
    bad = offer(cem, league_id, team_of["Dee"], bad_gives, bad_gets)
    dee.open(bad).send("/answer", yes=1)
    for person in (ana, ben, eli):
        person.open(bad).send("/vote", objects=1)
    assert "This trade was cancelled" in cem.open(bad).text()
    world.wait_until("2027-06-15T11:00:00Z", step_hours=1)
    book.change(team_of["Ana"], [gives], [gets])
    book.change(team_of["Ben"], [gets], [gives])
    assert "This trade went through" in ana.open(address).text()
    open_everything(fay, league_id)

    # Week 4: Eli drops somebody and plays the week with an empty place. The commissioner puts Fay's team right.
    world.wait_until("2027-06-21T10:00:00Z")
    gone = by_role(book, team_of["Eli"], "Jungle")
    eli.open(f"/l/{league_id}/moves/new?drop={code(gone)}").send("/moves")
    book.change(team_of["Eli"], [gone])
    wrong, right = by_role(book, team_of["Fay"], "Top"), free_player(book, teams, "Top")
    ana.open(f"/l/{league_id}/manage/rosters/{team_of['Fay']}").send(
        f"/rosters/{team_of['Fay']}", out=code(wrong).replace("-", ":"), **{"in": code(right).replace("-", ":")}, why="Fay asked for it")
    book.change(team_of["Fay"], [wrong], [right])

    # Week 5: a statistic of week 3 is corrected, after that week was closed.
    world.wait_until("2027-06-28T10:00:00Z")
    assert "Fay asked for it" in ben.open(f"/l/{league_id}/history").text()
    star = next(item for item in sorted(book.roster(team_of["Ben"], "2027-06-16")) if item[0] == "player")
    line = db.one("""SELECT x.game_id, s.match_date FROM player_games x JOIN pro_games g ON g.id = x.game_id
                     JOIN pro_series s ON s.id = g.series_id
                     WHERE x.player_id = ? AND s.match_date BETWEEN '2027-06-16' AND '2027-06-20'""", (star[1],))
    db.query("UPDATE player_games SET kills = kills + 40 WHERE game_id = ? AND player_id = ?", (line["game_id"], star[1]))
    scoring.queue_day(SPRING, line["match_date"], world.now)
    world.jobs()
    compare_table(world, book, ana, teams)

    # The playoffs: the first four, 1st against 4th and 2nd against 3rd.
    world.wait_until("2027-07-12T12:00:00Z")
    table = [team_id for team_id, _, _ in compare_table(world, book, fay, teams)]
    semis = db.query("SELECT * FROM matchups WHERE league_id = ? AND kind = 'playoff' AND round_no = 1", (league_id,))
    assert {frozenset((row["home_team_id"], row["away_team_id"])) for row in semis} == {
        frozenset((table[0], table[3])), frozenset((table[1], table[2]))}
    for person in teams.values():
        open_everything(person, league_id)
    world.wait_until("2027-07-26T12:00:00Z")
    results = our_results(world, book, "playoff")
    assert len(results) == 3 and set(results[2][:2]) == {results[0][4], results[1][4]}
    champion = results[2][4]
    assert f"{teams[champion].name}'s Team" in ana.open(f"/l/{league_id}/").text()
    assert compare_scores(world, book, teams) > 200

    # Closing it. The form suggests the winner of the final. After that nothing can change any more.
    ana.open(f"/l/{league_id}/manage/close").send("/manage/close", sure=1)
    league = db.one("SELECT * FROM leagues WHERE id = ?", (league_id,))
    assert (league["status"], league["champion_team_id"]) == ("complete", champion)
    assert f"{teams[champion].name}'s Team" in re.search(r"Champions.*", ben.open(f"/l/{league_id}/history").text())[0]
    for person in teams.values():
        open_everything(person, league_id)

    # The next season: the same people, teams and rules, and a draft in the order of last season reversed or drawn.
    world.next_split()
    ana.open(f"/l/{league_id}/manage/next").send("/manage/next", competition_id=AUTUMN, draft_day="2027-08-28")
    new_id = int(ana.path.split("/")[2])
    assert new_id != league_id and "LCK 2027 Rounds 3-4" in ana.text()
    old_people, new_people = ([(row["display_name"], row["name"], row["role"]) for row in db.query(
        """SELECT u.display_name, t.name, m.role FROM league_members m JOIN users u ON u.id = m.user_id
           JOIN fantasy_teams t ON t.league_id = m.league_id AND t.id = m.fantasy_team_id
           WHERE m.league_id = ? ORDER BY t.id""", (one,))] for one in (league_id, new_id))
    assert old_people == new_people and len(new_people) == 6
    world.league_id = new_id
    finish_setup(ana, new_id)
    teams = {row["fantasy_team_id"]: person for person in teams.values() for row in db.query(
        "SELECT * FROM league_members WHERE league_id = ? AND user_id = ?", (new_id, person.id))}
    world.set_clock("2027-08-28T18:00:00Z")
    for person in teams.values():
        person.open(f"/l/{new_id}/draft")
    assert ana.room("admin/start")["ok"]
    world.draft_everything(teams)
    new_book = Book(world)
    new_book.competition = AUTUMN
    new_book.drafted(ana.room()["picks"])
    world.wait_until("2027-09-13T12:00:00Z")
    compare_table(world, new_book, ana, teams)
    compare_scores(world, new_book, teams)
    compare_what_is_shown_of_last_season(ben, league_id)


def compare_what_is_shown_of_last_season(person, league_id):
    """The new season has not touched the old one."""
    assert len(db.query("SELECT 1 FROM matchups WHERE league_id = ? AND is_final = 1", (league_id,))) == 21
    open_everything(person, league_id)


# ── Two, and an odd number ───────────────────────────────────────────────────

def begin(world, teams):
    """The server drafts for everybody. Returns our bookkeeping."""
    boss, book = next(iter(teams.values())), Book(world)
    finish_setup(boss, world.league_id)
    boss.open(f"/l/{world.league_id}/draft")
    assert boss.room("admin/start")["ok"]
    world.draft_everything({}, absent=list(teams))
    book.drafted(boss.room()["picks"])
    return book


def play_through(world, teams, book):
    """The season runs to its end, whoever wins."""
    boss = next(iter(teams.values()))
    for moment in ("2027-06-04T12:00:00Z", "2027-06-14T12:00:00Z", "2027-07-12T12:00:00Z", "2027-07-26T12:00:00Z"):
        world.wait_until(moment, step_hours=6)
        for person in (boss, list(teams.values())[-1]):
            open_everything(person, world.league_id)
    compare_table(world, book, boss, teams)
    compare_scores(world, book, teams)


def swap_between_two_matches(world, teams, book):
    """The first match of a day has begun. Who goes now still scores in the second one, for the old team."""
    first, second = db.query("SELECT * FROM pro_series WHERE competition_id = ? ORDER BY starts_at LIMIT 2", (SPRING,))
    assert first["match_date"] == second["match_date"]
    world.wait_until(moves.hours_later(first["starts_at"], .5), step_hours=6)
    playing = {("player", row["player_id"]) for row in db.query(
        "SELECT player_id FROM competition_players WHERE competition_id = ? AND pro_team_id IN (?, ?)",
        (SPRING, second["team_a_id"], second["team_b_id"]))}
    team_id, gone = next((team_id, item) for team_id in teams for item in sorted(book.roster(team_id) & playing))
    new = free_player(book, teams, role_of(gone))
    assert f"{name(new)} is on your team now" in ask_for(teams[team_id], world.league_id, new, gone)
    book.change(team_id, [gone], [new])
    assert gone in book.roster(team_id, first["match_date"]) and gone not in book.roster(team_id)


def test_a_league_of_two(tmp_path, monkeypatch):
    world = World(tmp_path / "two.db", monkeypatch, PEOPLE[:2], seed=2)
    teams = create_and_fill(world, PEOPLE[:2], competition_id=SPRING, **{
        "playoffs.teams": 2, "waivers.mode": "rolling", "trades.veto": "no_trades"})
    book = begin(world, teams)
    play_through(world, teams, book)
    results = our_results(world, book, "playoff")
    assert len(our_results(world, book, "regular")) == 7 and len(results) == 1
    league = db.one("SELECT * FROM leagues WHERE id = ?", (world.league_id,))
    assert league["champion_team_id"] == results[0][4]


def test_a_league_of_five(tmp_path, monkeypatch):
    """Somebody has a bye every week, the first of the table skips the semi-final, and rosters lock day by day."""
    world = World(tmp_path / "five.db", monkeypatch, PEOPLE[:5], seed=3)
    teams = create_and_fill(world, PEOPLE[:5], competition_id=SPRING, **{
        "playoffs.teams": 3, "lock.mode": "day", "waivers.mode": "first_come"})
    book = begin(world, teams)
    swap_between_two_matches(world, teams, book)
    play_through(world, teams, book)
    assert len(our_results(world, book, "regular")) == 12                  # two matchups a week, six weeks
    first = compare_table(world, book, next(iter(teams.values())), teams)[0][0]
    semi, final = our_results(world, book, "playoff")
    assert first not in semi[:2] and first in final[:2] and semi[4] in final[:2]
    league = db.one("SELECT * FROM leagues WHERE id = ?", (world.league_id,))
    assert league["champion_team_id"] == final[4]
