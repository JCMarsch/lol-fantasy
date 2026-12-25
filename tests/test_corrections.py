"""The site admin puts a result right by hand: through the real pages, and what a later import may do to it.

In the season of tests/season_2027.py game 328 is the first of Gen.G against T1 on 5 May, in week 5, which is closed.
Gen.G (team 2) won it. Faker is player 12, Chovy 22.
"""

import pytest

from database import connection as db
from database import pro
from integrations.leaguepedia import Leaguepedia
from integrations.oracle_csv import OracleCsv
from services import competitions, corrections, ingest, jobs, scoring
from services.competitions import CompetitionError
from tests.season_2027 import EMPTY, FINISHED, RUNNING
from tests.test_manage import browser, text_of  # noqa: F401
from tests.test_pro_data import (PAGE, empty, everything, game_rows, imported, lck, lec, upload, wiki, winter_file,  # noqa: F401
                                 write_csv)
from tests.test_site import admin, at_once, send  # noqa: F401
from tests.website import COMMISSIONER, MANAGER, SITE_ADMIN, WATCHER, everything_in, sign_in

GAME, DAY, GEN, T1, FAKER, CHOVY = 328, "2027-05-05", 2, 1, 12, 22
PAGE_OF_FAKER = f"games/{GAME}/players/{FAKER}"


def line(player_id=FAKER, game_id=GAME):
    row = db.one("SELECT * FROM player_games WHERE game_id = ? AND player_id = ?", (game_id, player_id))
    return dict(row) if row else None


def points(player_id=FAKER, league_id=RUNNING, day=DAY):
    row = db.one("SELECT points FROM scores WHERE league_id = ? AND match_date = ? AND player_id = ?", (league_id, day, player_id))
    return row["points"] if row else None


def everybodys_points(league_id=RUNNING):
    return [tuple(row) for row in db.query("SELECT * FROM matchups WHERE league_id = ? AND week_no <= 5 ORDER BY id", (league_id,))]


def facts():
    """The statistics and the results, and who can be drafted."""
    return {table: sorted(tuple(row) for row in db.query(f"SELECT * FROM {table} ORDER BY 1, 2"))
            for table in ("player_games", "team_games", "pro_series", "competition_players")}


def undo_newest(browser):  # noqa: F811
    number = db.one("SELECT MAX(id) FROM corrections WHERE undone_at IS NULL")[0]
    return send(browser, f"corrections/{number}/undo")


# ── The numbers of one player ────────────────────────────────────────────────

def test_numbers_are_put_right_and_a_closed_week_counts_again(admin, at_once):  # noqa: F811
    """0 kills become 20. The matchup of a week that closed long ago changes, last year's league does not."""
    before, old_points, old_matchups, last_year = facts(), points(), everybodys_points(), everything_in(FINISHED)
    page = text_of(admin.get(f"/site/{PAGE_OF_FAKER}"))
    assert "Faker, game 1" in page and "GEN v T1" in page or "T1 v GEN" in page
    said = send(admin, PAGE_OF_FAKER, kills="20", deaths="6", assists="6", cs="", played=str(FAKER))
    assert "Faker: kills 20 (was 4), CS not known (was 239). The points are being worked out again." in said
    assert "By hand" in said and "Site admin, " in said
    assert (line()["kills"], line()["cs"], line()["corrected"]) == (20, None, 1)
    assert points() != old_points and everybodys_points() != old_matchups
    spot = db.one("SELECT * FROM scores WHERE league_id = 2 AND match_date = ? AND player_id = ?", (DAY, FAKER))
    assert spot["is_partial"] == 1                       # a blank is not 0

    row = db.one("SELECT * FROM corrections")
    assert (row["made_by"], row["made_at"], row["undone_at"]) == (SITE_ADMIN, "2027-05-14T17:40:00Z", None)
    assert "Faker: kills 20" in text_of(admin.get("/site/competitions/2"))

    assert "It is as it was before." in undo_newest(admin)
    assert facts() == before and points() == old_points and everybodys_points() == old_matchups
    assert "Undone by Site admin" in text_of(admin.get("/site/matches/131"))
    assert db.one("SELECT undone_by FROM corrections")[0] == SITE_ADMIN
    assert everything_in(FINISHED) == last_year


def test_deaths_of_the_team_follow(admin, at_once):  # noqa: F811
    team = "SELECT deaths FROM team_games WHERE game_id = ? AND pro_team_id = ?"
    before = db.one(team, (GAME, T1))[0]
    send(admin, PAGE_OF_FAKER, kills="4", deaths="8", assists="6", cs="239")
    assert db.one(team, (GAME, T1))[0] == before + 2
    undo_newest(admin)
    assert db.one(team, (GAME, T1))[0] == before


@pytest.mark.parametrize("fields, sentence", [
    ({"kills": "4", "deaths": "6", "assists": "6", "cs": "239"}, "Nothing is different"),
    ({"kills": "many"}, "is not a whole number"), ({"kills": "-1"}, "is not a whole number"),
    ({"kills": "1.5"}, "is not a whole number"), ({"kills": "9" * 40}, "is not a whole number"),
    ({"kills": "100"}, "kills can be 0 to 99"), ({"cs": "2001"}, "CS can be 0 to 2000"),
    ({"played": str(CHOVY)}, "Chovy has a line in this game already"), ({"played": "9999"}, "not in this competition")])
def test_numbers_that_cannot_be(admin, fields, sentence):  # noqa: F811
    before = facts()
    answer = admin.post(f"/site/{PAGE_OF_FAKER}", data=fields)
    assert answer.status_code == 400 and sentence in text_of(answer)
    assert facts() == before and db.one("SELECT COUNT(*) FROM corrections")[0] == 0


# ── Who played, and who won ──────────────────────────────────────────────────

def test_somebody_else_played(admin, at_once):  # noqa: F811
    before, old_points = facts(), points()
    db.query("INSERT INTO players (id, name) VALUES (900, 'Poby')")
    db.query("INSERT INTO competition_players (competition_id, player_id, pro_team_id, role) VALUES (2, 900, 1, 'Mid')")
    assert "Poby (T1)" in text_of(admin.get(f"/site/{PAGE_OF_FAKER}"))
    said = send(admin, PAGE_OF_FAKER, kills="5", deaths="6", assists="6", cs="239", played="900")
    assert "Poby played, not Faker: kills 5 (was 4)." in said
    assert line() is None and (line(900)["kills"], line(900)["corrected"], line(900)["pro_team_id"]) == (5, 1, T1)
    assert points() != old_points
    # The same line once more. Then only the newer one can be undone.
    assert "Poby: kills 6 (was 5)." in send(admin, f"games/{GAME}/players/900", kills="6", deaths="6", assists="6", cs="239")
    oldest = db.one("SELECT MIN(id) FROM corrections")[0]
    assert "Undo that one first" in send(admin, f"corrections/{oldest}/undo")
    undo_newest(admin)
    undo_newest(admin)
    db.query("DELETE FROM competition_players WHERE player_id = 900")
    assert facts() == before and points() == old_points
    assert "undone already" in send(admin, f"corrections/{oldest}/undo")


def test_the_other_team_won(admin, at_once):  # noqa: F811
    """Gen.G had won the series 2-1. Without this game T1 have won it, because the result follows the games."""
    before, old = facts(), (points(), points(CHOVY))
    said = send(admin, f"games/{GAME}/winner", pro_team_id=T1)
    assert "T1 won, not Gen.G." in said and "By hand" in said
    assert (line()["win"], line(CHOVY)["win"], line()["corrected"]) == (1, 0, 0)          # its other numbers stay free
    assert db.one("SELECT SUM(win) FROM team_games WHERE game_id = ? AND pro_team_id = ?", (GAME, T1))[0] == 1
    series = pro.series(131)
    assert {series["team_a_id"]: series["wins_a"], series["team_b_id"]: series["wins_b"]} == {T1: 2, GEN: 1}
    assert (points(), points(CHOVY)) != old
    assert "Nothing is different" in send(admin, f"games/{GAME}/winner", pro_team_id=T1)
    assert "did not play" in send(admin, f"games/{GAME}/winner", pro_team_id=5)
    assert "did not play" in send(admin, f"games/{GAME}/winner")
    undo_newest(admin)
    assert facts() == before and (points(), points(CHOVY)) == old


# ── Team and role ────────────────────────────────────────────────────────────

def test_a_players_team_and_role(admin):  # noqa: F811
    old = dict(pro.pool_row(2, FAKER))
    said = send(admin, f"competitions/2/players/{FAKER}", pro_team_id=GEN, role="ADC")
    assert "Faker: Gen.G, Bot (was T1, Mid)." in said and "By hand" in said
    row = pro.pool_row(2, FAKER)
    assert (row["pro_team_id"], row["role"], row["set_by_admin"], row["active"]) == (GEN, "ADC", 1, 1)
    history = text_of(sign_in(admin, COMMISSIONER) or admin.get(f"/l/{RUNNING}/history"))
    assert "Corrected by hand: Faker: Gen.G, Bot (was T1, Mid)." in history

    sign_in(admin, SITE_ADMIN)
    answer = admin.post(f"/site/competitions/2/players/{FAKER}", data={"pro_team_id": GEN, "role": "ADC"})
    assert answer.status_code == 400 and "Nothing is different" in text_of(answer)
    for wrong in ({"pro_team_id": 999, "role": "Mid"}, {"pro_team_id": T1, "role": "Coach"}, {}):
        assert admin.post(f"/site/competitions/2/players/{FAKER}", data=wrong).status_code == 400
    undo_newest(admin)
    assert dict(pro.pool_row(2, FAKER)) == old


def test_nobody_changes_teams_under_a_draft(admin, monkeypatch):  # noqa: F811
    send(admin, f"competitions/2/players/{FAKER}", pro_team_id=GEN, role="Mid")
    before = facts()
    monkeypatch.setattr(ingest, "drafting", lambda competition_id: True)
    answer = admin.post(f"/site/competitions/2/players/{CHOVY}", data={"pro_team_id": T1, "role": "Mid"})
    assert answer.status_code == 400 and "A league is drafting" in text_of(answer)
    assert "A league is drafting" in undo_newest(admin) and facts() == before


# ── What the leagues see ─────────────────────────────────────────────────────

def test_the_leagues_are_told(admin, at_once):  # noqa: F811
    send(admin, PAGE_OF_FAKER, kills="20", deaths="6", assists="6", cs="239")
    send(admin, f"games/{GAME}/winner", pro_team_id=T1)
    undo_newest(admin)
    for user_id in (COMMISSIONER, MANAGER, WATCHER):
        sign_in(admin, user_id)
        page = text_of(admin.get(f"/l/{RUNNING}/history"))
        assert "Corrected by hand, T1 v GEN on Wed 5 May, game 1: Faker: kills 20 (was 4)." in page
        assert "A correction was undone, T1 v GEN on Wed 5 May, game 1: T1 won, not Gen.G." in page
        assert "put right by hand" in text_of(admin.get(f"/l/{RUNNING}/matches/131"))
    for league_id in (FINISHED, EMPTY):
        assert db.one("SELECT COUNT(*) FROM league_log WHERE league_id = ? AND action = 'result_corrected'", (league_id,))[0] == 0


def test_the_winner_by_hand_is_marked_for_the_league(admin, at_once):  # noqa: F811
    send(admin, f"games/{GAME}/winner", pro_team_id=T1)
    sign_in(admin, MANAGER)
    assert text_of(admin.get(f"/l/{RUNNING}/matches/131")).count("(put right by hand)") == 2


def test_the_points_follow_later_if_a_job_is_running(admin, monkeypatch):  # noqa: F811
    monkeypatch.setattr(jobs, "start", lambda job: False)
    assert "in the next few minutes" in send(admin, PAGE_OF_FAKER, kills="20", deaths="6", assists="6", cs="239")
    assert db.one("SELECT match_date FROM scores_due WHERE league_id = 2")[0] == DAY       # the day waits


def test_pages_without_anything(admin):  # noqa: F811
    assert "None yet" not in text_of(admin.get("/site/competitions/2/matches"))
    page = admin.get("/site/competitions/2/matches").text
    assert page.count("/site/matches/") == 30 and "more" in page
    assert admin.get("/site/competitions/2/matches?all=1").text.count("/site/matches/") == 56
    number = competitions.add("LEC", 2027, "Summer", "LEC Summer 2027", "Europe", "Europe/Berlin")
    assert "None yet" in text_of(admin.get(f"/site/competitions/{number}/matches"))
    assert "None yet" in text_of(admin.get(f"/site/competitions/{number}/players"))
    for address in (f"competitions/{number}/players/{FAKER}", "competitions/99/matches", "competitions/99/players", "matches/150",
                    "matches/9999", "games/9999/players/12", f"games/{GAME}/players/50", "competitions/2/players/9999"):
        assert admin.get(f"/site/{address}").status_code == 404, address
    for address in ("games/9999/winner", "corrections/9999/undo", "games/9999/players/12"):
        assert admin.post(f"/site/{address}").status_code == 404, address


# ── A later import leaves it alone ───────────────────────────────────────────

@pytest.fixture
def recorded(imported):  # noqa: F811
    """The recorded week of Leaguepedia, and the person who runs the site."""
    db.query("INSERT INTO users (id, username, password_hash, display_name, created_at) VALUES (1, 'boss', 'x', 'Boss', 'now')")
    return imported


def number_of(name):
    return db.one("SELECT id FROM players WHERE name = ?", (name,))["id"]


def fetch(competition_id):
    report = ingest.run(competition_id, Leaguepedia())
    return report["changed_games"], report["changed_series"], report["pool_changes"]


def first_game():
    return pro.game_from_source("leaguepedia", f"{PAGE}_Week 1_1_1")["id"]


def test_an_import_keeps_the_numbers_and_who_played(recorded, wiki):  # noqa: F811
    game_id, zeus = first_game(), number_of("Zeus")
    team = line(zeus, game_id)["pro_team_id"]
    db.query("INSERT INTO players (id, name) VALUES (900, 'Substitute')")
    pro.set_pool_row(recorded, 900, team, "Top", 1, 0)
    before = facts()
    corrections.correct_line(game_id, zeus, 900, {"kills": 11}, 1)
    after = facts()
    assert fetch(recorded) == fetch(recorded) == (0, 0, 0) and facts() == after
    # The source changes another number of him: his line is still the corrected one.
    wiki.line("Week 1_1_1", "Zeus")["Assists"] = "17"
    assert fetch(recorded) == (0, 0, 0) and line(900, game_id)["kills"] == 11 and line(zeus, game_id) is None

    corrections.undo(1, 1)
    assert facts() == before
    assert fetch(recorded) == (1, 0, 0) and line(zeus, game_id)["assists"] == 17             # the source decides again


def test_two_people_in_the_wrong_places(recorded):
    """The substitute played for Zeus, and the source has Zeus where Kanavi really was. One after the other."""
    game_id, zeus, jungler = first_game(), number_of("Zeus"), number_of("Kanavi")
    team = line(zeus, game_id)["pro_team_id"]
    db.query("INSERT INTO players (id, name) VALUES (900, 'Substitute')")
    pro.set_pool_row(recorded, 900, team, "Top", 1, 0)
    before = facts()
    corrections.correct_line(game_id, zeus, 900, {}, 1)
    corrections.correct_line(game_id, jungler, zeus, {}, 1)
    after = facts()
    assert fetch(recorded) == (0, 0, 0) and facts() == after
    assert line(jungler, game_id) is None and line(900, game_id) and line(zeus, game_id)
    corrections.undo(2, 1)
    corrections.undo(1, 1)
    assert facts() == before and fetch(recorded) == (0, 0, 0)


def test_the_source_puts_it_right_by_itself(recorded, wiki):  # noqa: F811
    """Later the source has the substitute too, and Zeus in another place. Both are taken as they are listed now."""
    game_id, zeus = first_game(), number_of("Zeus")
    db.query("INSERT INTO players (id, name) VALUES (900, 'Substitute')")
    pro.set_player_name("leaguepedia", "Substitute", 900)
    pro.set_pool_row(recorded, 900, line(zeus, game_id)["pro_team_id"], "Top", 1, 0)
    corrections.correct_line(game_id, zeus, 900, {}, 1)
    wiki.line("Week 1_1_1", "Zeus")["Link"] = "Substitute"
    wiki.line("Week 1_1_1", "Kanavi")["Link"] = "Zeus"
    ingest.run(recorded, Leaguepedia())
    assert line(900, game_id) and line(zeus, game_id) and line(number_of("Kanavi"), game_id) is None
    assert len(pro.player_lines(game_id)) == 10


def test_an_import_keeps_the_winner_and_the_result(recorded):
    game_id = first_game()
    series_id = pro.game(game_id)["series_id"]
    before = facts()
    loser = next(row for row in pro.team_lines(game_id) if not row["win"])
    old = pro.series(series_id)
    corrections.correct_winner(game_id, loser["pro_team_id"], 1)
    new, after = pro.series(series_id), facts()
    assert (new["wins_a"], new["wins_b"]) != (old["wins_a"], old["wins_b"]) and sum(row["win"] for row in pro.team_lines(game_id)) == 1
    assert fetch(recorded) == fetch(recorded) == (0, 0, 0) and facts() == after
    corrections.undo(1, 1)
    assert facts() == before and fetch(recorded) == (0, 0, 0)


def test_the_result_waits_until_every_game_is_here(lec, tmp_path):  # noqa: F811
    """Two of three games are in when the winner of the first one is put right. The third comes later."""
    db.query("INSERT INTO users (id, username, password_hash, display_name, created_at) VALUES (1, 'boss', 'x', 'Boss', 'now')")
    path = winter_file(tmp_path, third_game=False)
    ingest.upload(OracleCsv(path))
    competitions.map_label("oracle", "LEC|2027|Winter", lec)
    upload(path)
    [series] = pro.series_rows(lec)
    db.query("UPDATE pro_series SET state = 'finished', wins_a = 2, wins_b = 1")           # from a fixture list
    first = pro.games_of_series(series["id"])[0]["id"]
    fnatic = db.one("SELECT id FROM pro_teams WHERE name = 'Fnatic'")["id"]
    corrections.correct_winner(first, fnatic, 1)
    assert (pro.series(series["id"])["wins_a"], pro.series(series["id"])["wins_b"]) == (2, 1)
    ingest.upload(OracleCsv(winter_file(tmp_path)))
    row = pro.series(series["id"])
    assert {row["team_a_id"]: row["wins_a"], row["team_b_id"]: row["wins_b"]}[fnatic] == 2 and row["games"] == 3
    after = facts()
    [report] = ingest.upload(OracleCsv(winter_file(tmp_path)))
    assert (report["changed_games"], report["changed_series"], report["days"]) == (0, 0, []) and facts() == after


def test_an_import_keeps_team_and_role(recorded, wiki):  # noqa: F811
    zeus, other = number_of("Zeus"), pro.competition_teams(recorded)[0]["pro_team_id"]
    corrections.correct_player(recorded, zeus, other, "Support", 1)
    assert fetch(recorded) == (0, 0, 0)
    assert (pro.pool_row(recorded, zeus)["pro_team_id"], pro.pool_row(recorded, zeus)["role"]) == (other, "Support")
    corrections.undo(1, 1)
    assert pro.pool_row(recorded, zeus)["set_by_admin"] == 0 and fetch(recorded) == (0, 0, 0)


def test_a_mistake_half_way_leaves_nothing_behind(recorded, monkeypatch):
    before = everything()
    monkeypatch.setattr(scoring, "queue_day", lambda *details: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        corrections.correct_line(first_game(), number_of("Zeus"), number_of("Zeus"), {"kills": 30}, 1)
    assert everything() == before and db.one("SELECT COUNT(*) FROM corrections")[0] == 0
    with pytest.raises(CompetitionError):
        corrections.correct_line(first_game(), 12345, 12345, {"kills": 3}, 1)
