"""The Players list, a page about one player or pro team, and the list for the draft, through the real website."""

import re

import pytest

from database import connection as db
from services import draft, moves, player_facts, projections, rules
from tests import draft_helpers
from tests.season_2027 import player, pro_team_item
from tests.test_moves import change_rules
from tests.test_week_page import (ALEX, EMPTY, FINISHED, NEWCOMER, PRIYA, RUNNING, STRANGER, WATCHER, read, words)
from tests.website import sign_in

SITE_ADMIN = 1


def page_of(client, user_id, address):
    sign_in(client, user_id)
    answer = client.get(address)
    assert answer.status_code == 200, f"{address}: {answer.status_code}"
    return answer.get_data(as_text=True)


def shown(page):
    """The names in the list, in order, without the rows that do not match the search."""
    rows = re.findall(r"<tr(?P<tag>[^>]*data-find[^>]*)>(.*?)</tr>", page, re.S)
    return [re.search(r'<b class="name">(.*?)</b>', row)[1] for tag, row in rows if " hidden" not in tag]


# ── Who may see it, in every kind of league ──────────────────────────────────

@pytest.mark.parametrize("address", ["/players", "/players/{player}", "/pro-teams/{team}"])
def test_everybody_in_the_league_and_nobody_else(season_app, address):
    client = season_app.test_client()
    address = address.format(player=player("Ruler")[1], team=pro_team_item("T1")[1])
    assert client.get(f"/l/{RUNNING}{address}").status_code == 302
    for user, league in ((STRANGER, RUNNING), (SITE_ADMIN, RUNNING), (NEWCOMER, RUNNING), (ALEX, EMPTY)):
        sign_in(client, user)
        assert client.get(f"/l/{league}{address}").status_code == 404, (user, league)
    for user in (ALEX, PRIYA, WATCHER):
        for league in (RUNNING, FINISHED):
            sign_in(client, user)
            assert client.get(f"/l/{league}{address}").status_code == 200, (user, league)


def test_an_empty_league(season_app):
    client = season_app.test_client()
    assert "Players" in read(client, NEWCOMER, f"/l/{EMPTY}/players")
    for address in ("/players/999999", "/pro-teams/999999", "/players/99999999999999999999999"):
        assert client.get(f"/l/{EMPTY}{address}").status_code == 404
    db.query("UPDATE leagues SET status = 'active' WHERE id = 3")
    assert client.get(f"/l/{EMPTY}/players").status_code == 200


# ── The list ─────────────────────────────────────────────────────────────────

def test_the_list_on_an_open_evening(season_tuesday, season_app, set_clock):
    set_clock(2027, 5, 11, 18, 0)
    client = season_app.test_client()
    text = read(client, ALEX, "/l/2/players")
    assert "Yours now" in text and "Against yours" in text


def test_searching_and_sorting_work_without_a_script(season_app):
    client = season_app.test_client()
    everybody = shown(page_of(client, ALEX, "/l/2/players?who=all&sort=average"))
    free = shown(page_of(client, ALEX, "/l/2/players?sort=average"))
    assert "Ruler" in everybody and "Ruler" not in free and set(free) < set(everybody)
    assert shown(page_of(client, ALEX, "/l/2/players?who=all&q=rUL")) == ["Ruler"]
    mids = shown(page_of(client, ALEX, "/l/2/players?who=all&role=Mid"))
    assert "Faker" in mids and "Ruler" not in mids
    averages = projections.details(2, [player(name) for name in mids], "2027-05-15")
    by_average = shown(page_of(client, ALEX, "/l/2/players?who=all&role=Mid&sort=average"))
    assert by_average == sorted(mids, key=lambda name: -averages[player(name)]["average"])


@pytest.mark.parametrize("query", ["?role=x&who=y&sort=z", "?q=%00%3Cscript%3E", "?for=player-9999999999999999999999",
                                   "?for=nobody", "?sort=best&role=Team&who=free"])
def test_strange_addresses(season_app, query):
    client = season_app.test_client()
    sign_in(client, ALEX)
    answer = client.get("/l/2/players" + query)
    assert answer.status_code in (200, 302) and b"<script>" not in answer.data


def test_a_search_is_shown_as_text(season_app):
    page = page_of(season_app.test_client(), ALEX, "/l/2/players?q=%22%3E%3Cb%3Ehello")
    assert "&#34;&gt;&lt;b&gt;hello" in page and '"><b>hello' not in page


def test_the_number_against_yours_is_the_difference(season_app):
    """What the list promises is what the two of them are projected, taken from the same place as every other page."""
    found = player_facts.board(2, "2027-05-14T17:40:00Z", 200)
    namgung, bluffing = found["people"][player("Namgung")], found["people"][player("Bluffing")]
    assert namgung["instead_of"] == player("Bluffing")
    assert namgung["gain"] == pytest.approx(namgung["projected"] - bluffing["projected"], abs=.06)
    expected = projections.still_to_come(2, [player("Namgung")], found["week"]["starts_on"], found["week"]["ends_on"])
    assert namgung["projected"] == expected[player("Namgung")]


def test_the_best_swap_needs_a_better_player(season_app):
    """Somebody with an easy week and a worse average is not suggested, nor is one who has hardly played."""
    found = player_facts.board(2, "2027-05-14T17:40:00Z", 200)
    better = player_facts.swaps(found)
    assert player_facts.best_swap(better) == (player("Bluffing"), found["people"][player("Namgung")])
    found["people"][player("Namgung")]["average"] = 1
    assert found["people"][player("Namgung")] not in player_facts.swaps(found).get(player("Bluffing"), [])
    found["people"][player("Namgung")].update(average=50, sure="guess")
    assert found["people"][player("Namgung")] not in player_facts.swaps(found).get(player("Bluffing"), [])


def test_locked_and_open(season_app):
    client = season_app.test_client()
    text = read(client, ALEX, "/l/2/players")
    assert "Locked until Sun 16 May, 23:00" in text and "Namgung for Bluffing is worth +" in text
    page = page_of(client, ALEX, "/l/2/players")
    link = re.search(r'href="(/l/2/moves/new\?add=player-\d+[^"]*)"', page)[1].replace("&amp;", "&")
    assert client.get(link).status_code == 200                                  # who goes is asked there


def test_one_of_yours_and_who_could_have_the_place(season_app):
    client = season_app.test_client()
    page = page_of(client, ALEX, f"/l/2/players?for={moves.item_code(player('Ruler'))}")
    assert "In place of Ruler" in words(page) and "Taeyoon" in shown(page) and "Namgung" not in shown(page)
    assert client.get(f"/l/2/players?for={moves.item_code(player('Faker'))}").status_code == 302      # not one of yours


def test_somebody_without_a_team_only_reads(season_app):
    page = page_of(season_app.test_client(), WATCHER, "/l/2/players")
    assert "/moves/new" not in page and "Against yours" not in page and shown(page)


def test_a_finished_league_has_no_buttons(season_app):
    page = page_of(season_app.test_client(), ALEX, "/l/1/players")
    assert "The season is over" in page and "/moves/new" not in page and "Ruler" in shown(page)


@pytest.mark.parametrize("shape", list(rules.SHAPES))
def test_every_shape_of_roster(season_app, shape):
    """With a Flex place, without a pro team, with fewer places: the pages about players and teams still open."""
    change_rules(season={"roster": rules.SHAPES[shape]})
    client = season_app.test_client()
    for address in ("/players", "/team", "/team/201", f"/players/{player('Ruler')[1]}"):
        assert read(client, ALEX, f"/l/2{address}")


def test_a_league_that_counts_points_only(season_app):
    change_rules(season={"format": "points", "roster": rules.SHAPES["Five roles and a pro team"]}, playoffs={"teams": 0})
    client = season_app.test_client()
    for address in ("/players", "/team", "/team/201", f"/players/{player('Ruler')[1]}", "/trades/new?with=201"):
        assert read(client, ALEX, f"/l/2{address}")


# ── One player ───────────────────────────────────────────────────────────────

def test_the_page_of_one_of_yours(season_app):
    text = read(season_app.test_client(), ALEX, f"/l/2/players/{player('Ruler')[1]}")
    assert "Bot, Gen.G" in text and "On your team" in text and "Swap for week 7" in text
    assert "You drafted them" in text and "Propose a trade" not in text


def test_the_buttons_that_apply_to_you(season_app):
    client = season_app.test_client()
    faker, namgung, ruler = (f"/l/2/players/{player(name)[1]}" for name in ("Faker", "Namgung", "Ruler"))
    page = page_of(client, ALEX, faker)
    assert "On <a href=\"/l/2/team/201\">Priya's team</a>" in page and "Propose a trade" in page
    assert client.get(re.search(r'href="(/l/2/trades/new[^"]*)"', page)[1].replace("&amp;", "&")).status_code == 200
    assert "Claim Namgung" in read(client, ALEX, namgung)
    for address in (faker, namgung, ruler):
        page = page_of(client, WATCHER, address)
        assert "/moves/new" not in page and "/trades/new" not in page
        assert "/trades/new" not in page_of(client, ALEX, address.replace("/l/2/", "/l/1/"))


def test_the_figures_come_from_the_rules_of_the_league(season_app):
    """Ruler's average is worked out here by hand, first with the usual rules and then with kills worth nothing."""
    def by_hand(kill):
        games = db.query("""SELECT pg.* FROM player_games pg JOIN pro_games ga ON ga.id = pg.game_id
                            JOIN pro_series s ON s.id = ga.series_id
                            WHERE pg.player_id = ? AND s.match_date >= '2027-01-01'""", (player("Ruler")[1],))
        worth = rules.for_day(2, "2027-05-14")["scoring"]
        points = [kill * game["kills"] + worth["death"] * game["deaths"] + worth["assist"] * game["assists"]
                  + worth["cs_per_10"] * game["cs"] / 10 + worth["win"] * game["win"] for game in games]
        return f"{sum(points) / len(points):.1f}"

    client, address = season_app.test_client(), f"/l/2/players/{player('Ruler')[1]}"
    assert f"Points a game {by_hand(rules.for_day(2, '2027-05-14')['scoring']['kill'])}" in read(client, ALEX, address)
    change_rules(scoring={"kill": 0})
    assert f"Points a game {by_hand(0)}" in read(client, ALEX, address)


def test_beside_each_figure_is_the_average_for_the_role(season_app):
    def average(column, whose, value):
        return db.one(f"""SELECT AVG(pg.{column}) AS n FROM player_games pg JOIN pro_games ga ON ga.id = pg.game_id
                          JOIN pro_series s ON s.id = ga.series_id WHERE s.match_date >= '2027-01-01' AND {whose} = ?""", (value,))["n"]

    bots = "(SELECT role FROM competition_players cp WHERE cp.competition_id = 2 AND cp.player_id = pg.player_id)"
    ruler, usual = average("cs", "pg.player_id", player("Ruler")[1]), average("cs", bots, "ADC")
    text = read(season_app.test_client(), ALEX, f"/l/2/players/{player('Ruler')[1]}")
    assert f"CS a game {ruler:.0f} Average bot {usual:.0f}" in text and round(ruler) != round(usual)


def test_the_weeks_add_up_to_what_the_team_was_paid(season_app):
    """The total beside a week is the same number that stands in the table of points by week on My team."""
    season_weeks = [dict(row) for row in db.query("SELECT * FROM fantasy_weeks WHERE league_id = 2 ORDER BY week_no")]
    told = player_facts.story(2, player("Ruler"), "2027-05-14T17:40:00Z", season_weeks)
    for week_no in range(1, 6):
        week = season_weeks[week_no - 1]
        stored = db.one("""SELECT SUM(points) AS n FROM scores WHERE league_id = 2 AND player_id = ?
                           AND match_date BETWEEN ? AND ?""", (player("Ruler")[1], week["starts_on"], week["ends_on"]))["n"]
        assert sum(match["total"] for match in told["matches"] if match["week"]["week_no"] == week_no) == pytest.approx(stored, abs=.05)


def test_who_has_had_them(season_app):
    text = read(season_app.test_client(), ALEX, f"/l/2/players/{player('Viper')[1]}")
    assert "Callum got them in a trade" in text or "Meera got them in a trade" in text
    assert "drafted them" in text


def test_somebody_who_has_not_played(season_app):
    db.query("INSERT INTO players (id, name) VALUES (9001, 'Rookie')")
    db.query("""INSERT INTO competition_players (competition_id, player_id, pro_team_id, role)
                SELECT competition_id, 9001, pro_team_id, role FROM competition_players WHERE player_id = ?""", (player("Ruler")[1],))
    client = season_app.test_client()
    text = read(client, ALEX, "/l/2/players/9001")
    assert "No games yet" in text and "Nobody has had them yet" in text and "Points a game" not in text
    assert client.get("/l/2/players").status_code == 200
    db.query("""INSERT INTO roster_moves (league_id, fantasy_team_id, kind, drop_player_id, status, submitted_at, resolved_at)
                VALUES (2, 200, 'drop', 9001, 'done', '2027-05-14T10:00:00Z', '2027-05-14T10:00:00Z')""")
    assert "Dropped again before they could score for anybody." in read(client, ALEX, "/l/2/players/9001")


def test_a_pro_team(season_app):
    text = read(season_app.test_client(), ALEX, f"/l/2/pro-teams/{pro_team_item('Gen.G')[1]}")
    assert "On your team" in text and "Barons a game" in text and "Line-up" in text and "Ruler" in text
    assert "Kills/deaths/assists" not in text


# ── The list for the draft ───────────────────────────────────────────────────

@pytest.fixture
def before_the_draft(tmp_path, monkeypatch):
    """A league with six teams that has not drafted yet. Its people are 1 to 6, and the league has number 1."""
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "draft.db"))
    draft_helpers.build(tmp_path / "draft.db")
    return draft_helpers.make_app().test_client()


def press(client, user_id, item, do, before=(), **more):
    sign_in(client, user_id)
    return client.post("/l/1/players/list", data={"item": moves.item_code(item), "do": do,
                                                  "before": ",".join(moves.item_code(one) for one in before), **more},
                       follow_redirects=True)


def saved(team_id):
    row = draft.real_draft(1)
    return draft.get_list(1, row["id"], team_id) if row else []


def test_the_list_is_the_one_of_the_draft_room(before_the_draft):
    client = before_the_draft
    first, second, third = ("player", 1), ("team", 2), ("player", 8)
    assert "Before the draft" in read(client, 2, "/l/1/players")
    assert "Your list is saved" in press(client, 2, first, "add").text
    press(client, 2, second, "add", [first])
    press(client, 2, third, "add", [first, second])
    assert saved(2) == [first, second, third] and saved(3) == []
    press(client, 2, third, "earlier", [first, second, third])
    assert saved(2) == [first, third, second]
    press(client, 2, first, "remove", [first, third, second])
    assert saved(2) == [third, second]
    sign_in(client, 2)
    assert [entry["item"] for entry in client.get("/l/1/draft/state").get_json()["queue"]] == [list(third), list(second)]


def test_an_old_page_can_not_undo_a_newer_list(before_the_draft):
    client = before_the_draft
    press(client, 2, ("player", 1), "add")
    answer = press(client, 2, ("player", 2), "add")                             # this page was opened before that
    assert saved(2) == [("player", 1)] and "Your list is saved" not in answer.text


def test_an_old_press_that_arrives_late_is_not_saved(before_the_draft):
    """They add somebody and take them off again. The list looks as it did at first, but "add" was meant for that time."""
    client, wish = before_the_draft, ("player", 1)
    assert 'name="list_no" value="0"' in page_of(client, 2, "/l/1/players")
    press(client, 2, wish, "add", list_no=0)
    press(client, 2, wish, "remove", [wish], list_no=1)
    assert 'name="list_no" value="2"' in page_of(client, 2, "/l/1/players") and saved(2) == []
    assert 'name="list_no" value="2"' in page_of(client, 2, "/l/1/players/1")
    press(client, 2, wish, "add", list_no=0)
    assert saved(2) == []
    press(client, 2, wish, "add", list_no=2)
    assert saved(2) == [wish]


def test_what_can_not_be_on_a_list(before_the_draft):
    client = before_the_draft
    assert "can&#39;t be drafted" in press(client, 2, ("player", 9999), "add").text and saved(2) == []
    for data in ({}, {"item": "x", "do": "add"}, {"item": "player-1", "do": "x"}, {"item": "player-1", "before": "x,,y"}):
        assert client.post("/l/1/players/list", data=data).status_code == 302
    assert saved(2) == []
    db.query("UPDATE drafts SET status = 'complete' WHERE league_id = 1")
    press(client, 2, ("player", 1), "add")
    assert saved(2) == []


def test_from_the_page_of_a_player(before_the_draft):
    client = before_the_draft
    page = page_of(client, 2, "/l/1/players/1")
    assert "Add to my list" in page and "Not drafted yet" in page
    answer = press(client, 2, ("player", 1), "add", **{"from": "player"})
    assert "Take off my list" in answer.text and answer.request.path == "/l/1/players/1"


def test_who_may_change_a_list(before_the_draft):
    client = before_the_draft
    assert client.post("/l/1/players/list").status_code in (302, 400)            # nobody is signed in
    for user in (draft_helpers.OUTSIDER, 21):                                    # 21 is in another league
        sign_in(client, user)
        assert client.post("/l/1/players/list", data={"item": "player-1", "do": "add"}).status_code == 404
    sign_in(client, draft_helpers.NO_TEAM)
    assert client.post("/l/1/players/list", data={"item": "player-1", "do": "add"}).status_code == 403
    assert "Add to my list" not in client.get("/l/1/players").text


def test_after_the_draft_there_is_no_list(season_app):
    client = season_app.test_client()
    before = [tuple(row) for row in db.query("SELECT * FROM draft_queue_items WHERE league_id = 2")]
    sign_in(client, ALEX)
    assert client.post("/l/1/players/list", data={"item": "player-1", "do": "add"}).status_code == 409
    assert client.post("/l/2/players/list", data={"item": "player-1", "do": "add"}).status_code == 302
    assert [tuple(row) for row in db.query("SELECT * FROM draft_queue_items WHERE league_id = 2")] == before
    assert "Add to my list" not in client.get("/l/2/players").text


def test_during_the_draft_the_ones_who_are_gone_say_so(before_the_draft):
    client = before_the_draft
    draft_id = draft.open_lobby(1, 1)
    draft.kick_off(1, draft_id, draft_helpers.points(), 1)
    db.query("""INSERT INTO draft_selections (league_id, draft_id, turn_no, team_id, player_id, role, source, made_ms, token)
                VALUES (1, ?, 1, 1, 1, 'Top', 'manual', 1, 'x')""", (draft_id,))
    text = read(client, 3, "/l/1/players?who=all")
    assert "The draft is running" in text and "Taken" in text
    assert "1 of 7 picked" in read(client, 1, "/l/1/team")
