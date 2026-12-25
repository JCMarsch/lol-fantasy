"""The pages of the person who runs the site, through the real website."""

import io
import re
import zipfile

import pytest

from database import connection as db
from database import pro, screens, users
from services import ingest, jobs, leagues
from tests.season_2027 import EMPTY, FINISHED, NOW, RUNNING
from tests.test_manage import browser, text_of  # noqa: F401
from tests.test_pictures import WEBP, art_folder  # noqa: F401
from tests.website import (COMMISSIONER, MANAGER, NEW_COMMISSIONER, SITE_ADMIN, STRANGER, WATCHER, everything_in, sign_in,
                           sign_out)

PAGES = ["", "competitions", "competitions/2", "competitions/2/matches", "competitions/2/players", "competitions/2/players/12",
         "matches/131", "games/328/players/12", "names", "people", "leagues", "pictures", "jobs", "backups"]
FORMS = ["competitions", "labels", "competitions/2/dates", "competitions/2/teams/1", "competitions/2/short-names", "competitions/2/fetch", "upload", "names",
         "games/328/players/12", "games/328/winner", "competitions/2/players/12", "corrections/1/undo",
         "names/all", "people/3/reset", "leagues/reopen", "pictures", "jobs/results", "jobs/backup"]


@pytest.fixture
def admin(browser):  # noqa: F811
    sign_in(browser, SITE_ADMIN)
    return browser


@pytest.fixture
def at_once(monkeypatch):
    """The buttons start the real jobs, but the page waits for them, so that a test can look at what they did."""
    monkeypatch.setattr(jobs, "start", jobs.run)


def send(browser, path, **fields):  # noqa: F811
    """Send a form and return the words on the page it leads to."""
    answer = browser.post(f"/site/{path}", data=fields)
    return text_of(browser.get(answer.location) if answer.status_code == 302 else answer)


# ── Who gets in ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("user_id", [None, STRANGER, WATCHER, MANAGER, COMMISSIONER, NEW_COMMISSIONER])
def test_the_site_pages_do_not_exist_for_others(browser, user_id):  # noqa: F811
    sign_in(browser, user_id) if user_id else sign_out(browser)
    for page in PAGES:
        assert browser.get(f"/site/{page}").status_code == 404, page
    for form in FORMS:
        assert browser.post(f"/site/{form}").status_code == 404, form
    if user_id:
        assert "/site/" not in browser.get("/me").text
    assert db.one("SELECT COUNT(*) FROM password_resets")[0] == 0


def test_the_site_admin_sees_every_page_but_no_league(admin):
    assert 'href="/site/"' in admin.get("/me").text
    for page in PAGES:
        assert admin.get(f"/site/{page}").status_code == 200, page
    for league_id in (FINISHED, RUNNING, EMPTY):
        assert admin.get(f"/l/{league_id}/table").status_code == 404
        assert admin.post(f"/l/{league_id}/manage/close", data={"sure": "1"}).status_code == 404
    page = admin.get("/site/leagues").text
    assert "The Rift Regulars" in page and "/l/" not in page and "Baron Nashor" not in page


def test_an_empty_site(admin):
    for table in ("competition_sources", "site_settings"):
        db.query(f"DELETE FROM {table}")
    assert "Nothing at the moment" in text_of(admin.get("/site/"))
    assert "Nowhere yet" in text_of(admin.get("/site/competitions/2"))
    assert "Every name is matched" in text_of(admin.get("/site/names"))


# ── Competitions ─────────────────────────────────────────────────────────────

NEW = {"code": "LEC", "year": "2027", "split": "Summer", "name": "LEC Summer 2027", "region": "Europe",
       "time_zone": "Europe/Berlin", "kind": "league", "starts_on": "2027-07-17", "ends_on": ""}


def test_adding_a_competition_and_saying_where_its_results_come_from(admin):
    assert "Now say where" in send(admin, "competitions", **NEW)
    row = pro.competition_named("LEC", 2027, "Summer")
    assert (row["name"], row["starts_on"], row["ends_on"], row["dates_confirmed"]) == ("LEC Summer 2027", "2027-07-17", None, 0)

    assert "Saved" in send(admin, "labels", source="leaguepedia", label="LEC/2027 Season/Summer", competition_id=row["id"])
    assert "Saved" in send(admin, "labels", source="oracle", label="LEC|2027|Summer", competition_id=row["id"])
    assert pro.main_source(row["id"]) == "leaguepedia"
    page = send(admin, "labels", source="oracle", label="LEC|2027|Summer", competition_id=row["id"], do="in charge")
    assert "Uploaded files. In charge" in page and pro.main_source(row["id"]) == "oracle"
    send(admin, "labels", source="oracle", label="LEC|2027|Summer", competition_id=row["id"], do="take off")
    assert pro.labels_of(row["id"], "oracle") == []
    assert "LEC|2027|Summer" in text_of(admin.get("/site/competitions"))                        # it waits there now

    assert "Saved" in send(admin, f"competitions/{row['id']}/dates", starts_on="2027-07-18", ends_on="2027-09-01", confirmed="1")
    assert tuple(pro.competition(row["id"]))[8:11] == ("2027-07-18", "2027-09-01", 1)


@pytest.mark.parametrize("change, sentence", [
    ({"name": ""}, "Fill in everything"), ({"year": "soon"}, "Fill in everything"), ({"year": "9" * 40}, "Fill in everything"),
    ({"time_zone": "Berlin"}, "not a time zone"), ({"ends_on": "2027-01-01"}, "before the first day"),
    ({"kind": "party"}, "The kind is one of"), ({"starts_on": "in May"}, "")])
def test_a_competition_that_is_wrong_keeps_what_was_typed(admin, change, sentence):
    before = len(pro.competitions())
    answer = admin.post("/site/competitions", data={**NEW, **change})
    assert answer.status_code == 400 and sentence in text_of(answer) and 'value="Summer"' in answer.text
    assert len(pro.competitions()) == before


def test_forms_about_a_competition_with_nonsense(admin):
    assert "last day is before" in send(admin, "competitions/2/dates", starts_on="2027-07-18", ends_on="2027-01-01")
    assert "exactly as the source writes it" in send(admin, "labels", source="leaguepedia", label=" ", competition_id=2)
    assert "exactly as the source writes it" in send(admin, "labels", source="the news", label="LCK", competition_id=2)
    assert "no such competition" in send(admin, "labels", source="oracle", label="LCK", competition_id=999)
    assert admin.post("/site/competitions/999/dates").status_code == 404
    assert admin.get("/site/competitions/999").status_code == 404


def test_a_team_is_knocked_out_and_comes_back(admin):
    team = pro.competition_teams(2)[0]
    assert "Out since Fri 14 May" in send(admin, f"competitions/2/teams/{team['pro_team_id']}", out="1", day="2027-05-14")
    assert pro.competition_teams(2)[0]["out_since"] == "2027-05-14"
    send(admin, f"competitions/2/teams/{team['pro_team_id']}")
    assert pro.competition_teams(2)[0]["out_since"] is None
    assert "not in this competition" in send(admin, "competitions/2/teams/99999", out="1", day="2027-05-14")


# ── A file with results ──────────────────────────────────────────────────────

HEAD = "gameid,league,year,split,date,game,position,teamname,result,playername,kills,deaths,assists,total cs,champion\n"


def test_the_short_names_of_the_pro_teams(admin):
    """Logos, team colours and cards go by them, and a team that no list knows arrives with its full name only."""
    db.query("UPDATE pro_teams SET short_name = name WHERE short_name = 'HLE'")
    team = db.one("SELECT id FROM pro_teams WHERE name = 'Hanwha Life Esports'")["id"]
    now = lambda: db.one("SELECT short_name FROM pro_teams WHERE id = ?", (team,))["short_name"]
    page = admin.get("/site/competitions/2").text
    assert re.search(rf'name="short-{team}" value=""', page) and 'value="GEN"' in page
    path = "competitions/2/short-names"
    assert "are saved" in send(admin, path, **{f"short-{team}": ""}) and now() == "Hanwha Life Esports"
    for wrong, sentence in (("gen", "Another pro team is called GEN"), ("H L", "1 to 5 letters"), ("HANWHA", "1 to 5 letters")):
        assert sentence in send(admin, path, **{f"short-{team}": wrong}) and now() == "Hanwha Life Esports"
    assert "are saved" in send(admin, path, **{f"short-{team}": " hle "}) and now() == "HLE"
    assert admin.post("/site/competitions/99/short-names").status_code == 404


def upload(browser, content, name="games.csv"):  # noqa: F811
    return browser.post("/site/upload", data={"file": (io.BytesIO(content), name)}, content_type="multipart/form-data")


def a_game(league="LEC"):
    lines = [HEAD]
    for team, won in (("Fnatic", 1), ("G2 Esports", 0)):
        for role in ("top", "jng", "mid", "bot", "sup"):
            lines.append(f"g1,{league},2027,Summer,2027-05-13 17:00:00,1,{role},{team},{won},{team[:2]}-{role},3,1,5,200,Jinx\n")
        lines.append(f"g1,{league},2027,Summer,2027-05-13 17:00:00,1,team,{team},{won},,15,5,25,,\n")
    return "".join(lines).encode()


def test_uploading_a_file_step_by_step(admin):
    answer = upload(admin, a_game())
    assert answer.status_code == 302 and "none of its competitions is known" in text_of(admin.get(answer.location))
    send(admin, "competitions", **NEW)
    number = pro.competition_named("LEC", 2027, "Summer")["id"]
    assert "LEC|2027|Summer" in text_of(admin.get("/site/competitions"))
    send(admin, "labels", source="oracle", label="LEC|2027|Summer", competition_id=number)
    page = text_of(upload(admin, a_game()))
    assert "LEC Summer 2027" in page and "12 names to match." in page

    waiting = text_of(admin.get("/site/names"))
    assert "Fnatic" in waiting and "Fn-top" in waiting
    assert "12 names to match" in text_of(admin.get("/site/"))
    assert "12 added" in send(admin, "names/all", do="new")
    page = text_of(upload(admin, a_game()))
    assert "1 new game" in page and "names to match." not in page
    assert "0 new games" in text_of(upload(admin, a_game()))                         # a second time changes nothing


@pytest.mark.parametrize("content, sentence", [
    (b"", "not an Oracle"), (b"a,b,c\n1,2,3\n", "not an Oracle"), (b"\xff\xfe\x00\x01" * 50, "cannot be read as CSV"),
    (b"gameid\x00,\x00", "")])
def test_a_file_that_is_something_else(admin, content, sentence):
    answer = upload(admin, content)
    assert answer.status_code == 302 and sentence in text_of(admin.get(answer.location))


def test_the_league_work_starts_at_once_and_the_pages_say_updated(admin, at_once):
    """A file with one match of league 2 that nobody had statistics for."""
    db.query("INSERT INTO competition_sources (source, source_key, competition_id) VALUES ('oracle', 'LCK|2027|Rounds 1-2', 2)")
    series = pro.series(147)
    lines = [HEAD]
    for team_id, name, won in ((series["team_a_id"], series["name_a"], 1), (series["team_b_id"], series["name_b"], 0)):
        pro.set_team_name("oracle", name, team_id)
        for one in [row for row in pro.pool(2) if row["pro_team_id"] == team_id]:
            pro.set_player_name("oracle", one["name"], one["player_id"])
            place = {"Top": "top", "Jungle": "jng", "Mid": "mid", "ADC": "bot", "Support": "sup"}[one["role"]]
            lines.append(f"g147,LCK,2027,Rounds 1-2,2027-05-15 08:00:00,1,{place},{name},{won},{one['name']},3,1,5,200,Jinx\n")
        lines.append(f"g147,LCK,2027,Rounds 1-2,2027-05-15 08:00:00,1,team,{name},{won},,15,5,25,,\n")
    assert screens.results_fetched_at(RUNNING) == "2027-05-11T14:02:20Z"

    page = text_of(upload(admin, "".join(lines).encode()))
    assert "1 new game" in page and "The points are being worked out now" in page
    assert db.one("SELECT COUNT(*) FROM scores WHERE league_id = 2 AND match_date = '2027-05-15'")[0] > 0
    assert db.one("SELECT COUNT(*) FROM job_runs WHERE job = 'league_work' AND status = 'ok'")[0] == 1
    assert screens.results_fetched_at(RUNNING) == NOW["friday"]
    sign_in(admin, MANAGER)
    assert "18:40" in text_of(admin.get(f"/l/{RUNNING}/matches"))


def test_a_file_that_could_not_be_stored_is_no_update(admin, at_once, monkeypatch):
    db.query("INSERT INTO competition_sources (source, source_key, competition_id) VALUES ('oracle', 'LEC|2027|Summer', 2)")
    monkeypatch.setattr(ingest, "drafting", lambda competition_id: True)
    assert "A league is drafting" in text_of(upload(admin, a_game()))
    assert screens.results_fetched_at(RUNNING) == "2027-05-11T14:02:20Z"


def test_the_points_follow_if_another_job_is_running(admin, monkeypatch):
    db.query("INSERT INTO competition_sources (source, source_key, competition_id) VALUES ('oracle', 'LEC|2027|Summer', 2)")
    monkeypatch.setattr(jobs, "start", lambda job: False)
    assert "The points follow in a few minutes" in text_of(upload(admin, a_game()))


def test_only_the_site_admin_may_send_a_very_big_file(admin, season_app):
    """With the form protection on, because it is the first to read a form."""
    big = a_game() + b"\n" * (21 * 1024 * 1024)
    token = re.search(r'name="csrf_token" value="([^"]+)"', admin.get("/site/competitions").text)[1]
    season_app.config["WTF_CSRF_ENABLED"] = True

    def sent(path, field):
        return admin.post(path, data={field: (io.BytesIO(big), "big.csv"), "csrf_token": token}, content_type="multipart/form-data")
    answer = sent("/site/upload", "file")
    assert answer.status_code == 302 and "none of its competitions is known" in text_of(admin.get(answer.location))
    answer = sent("/site/pictures", "zip")
    assert answer.status_code == 413 and "The largest file you can upload here is 20 MB." in text_of(answer)
    for user_id in (COMMISSIONER, MANAGER, STRANGER):
        sign_in(admin, user_id)
        assert sent("/site/upload", "file").status_code == 413, user_id                         # it is not even read
    sign_out(admin)
    assert sent("/site/upload", "file").status_code == 413
    season_app.config["WTF_CSRF_ENABLED"] = False        # without a token of their own the others would not get that far
    for user_id in (COMMISSIONER, MANAGER, STRANGER):
        sign_in(admin, user_id)
        assert sent("/site/upload", "file").status_code in (404, 413)
        assert sent(f"/l/{RUNNING}/moves", "file").status_code in (404, 405, 413)
    sign_out(admin)
    assert sent("/site/upload", "file").status_code in (404, 413)


def test_even_that_file_has_a_limit(admin, monkeypatch):
    import app
    monkeypatch.setattr(app, "MOST_BYTES_OF_RESULTS", 1024 * 1024)
    answer = upload(admin, a_game() + b"\n" * (2 * 1024 * 1024))
    assert answer.status_code == 413 and "here is 1 MB." in text_of(answer)


def test_no_file_at_all(admin):
    assert "Choose a file first" in send(admin, "upload")
    assert "Choose a zip file first" in send(admin, "pictures")


# ── Names ────────────────────────────────────────────────────────────────────

@pytest.fixture
def unknown_names(admin):
    db.query("""INSERT INTO site_settings (key, value) VALUES ('ingest:2:leaguepedia:results', ?)""", (
        '{"competition_id": 2, "source": "leaguepedia", "problems": ["The match A against B has no date."], "teams": ["T1 Esports"], '
        '"players": [{"key": "Chovy (Jeong)", "name": "Chovy", "team": "Gen.G", "role": "Mid"}, '
        '{"key": "Brand New", "name": "Brand New", "team": "Gen.G", "role": "Top"}]}',))
    db.query("DELETE FROM player_names WHERE source = 'leaguepedia'")
    return admin


def test_matching_names_one_by_one(unknown_names):
    admin, chovy = unknown_names, db.one("SELECT id FROM players WHERE name = 'Chovy'")["id"]
    assert "has no date" in text_of(admin.get("/site/competitions/2"))
    assert "Choose who it is first" in send(admin, "names", what="team", source="leaguepedia", name="T1 Esports", **{"is": ""})
    assert "T1 Esports is matched" in send(admin, "names", what="team", source="leaguepedia", name="T1 Esports", **{"is": "1"})
    assert pro.team_id("leaguepedia", "T1 Esports") == 1
    assert "matched already" in send(admin, "names", what="team", source="leaguepedia", name="T1 Esports", **{"is": "2"})
    assert "Chovy is matched" in send(admin, "names", what="player", source="leaguepedia", name="Chovy (Jeong)", **{"is": str(chovy)})
    assert pro.player_id("leaguepedia", "Chovy (Jeong)") == chovy
    assert "no such player" in send(admin, "names", what="player", source="leaguepedia", name="Brand New", **{"is": "99999"})
    assert "Brand New is matched" in send(admin, "names", what="player", source="leaguepedia", name="Brand New", **{"is": "new"})
    assert "Every name is matched" in text_of(admin.get("/site/names"))


def test_matching_those_that_are_spelled_the_same(unknown_names):
    assert "1 matched" in send(unknown_names, "names/all", do="same")
    assert "1 matched" not in send(unknown_names, "names/all", do="same")


# ── People ───────────────────────────────────────────────────────────────────

def test_a_link_for_a_new_password_is_shown_once(admin):
    page = admin.post("/site/people/3/reset")
    link = re.search(r"http://localhost/new-password/([\w-]+)", page.text)[1]
    assert "whoever opens it can sign in as Priya" in text_of(page) and page.headers["Cache-Control"] == "no-store"
    assert link not in admin.get("/site/people").text
    assert admin.post("/site/people/99999/reset").status_code == 404


# ── Leagues ──────────────────────────────────────────────────────────────────

def test_a_finished_season_is_opened_and_closed_again(admin):
    before = everything_in(FINISHED)
    assert "Tick the box" in send(admin, "leagues/reopen", league=FINISHED)
    assert "isn't over" in send(admin, "leagues/reopen", league=RUNNING, sure="1")
    assert "isn't over" in send(admin, "leagues/reopen", league=999, sure="1")
    assert "Tick the box" in send(admin, "leagues/reopen", league="x", sure="1")
    assert everything_in(FINISHED) == before

    assert "It is open again" in send(admin, "leagues/reopen", league=FINISHED, sure="1")
    league = users.league(FINISHED)
    assert (league["status"], league["completed_at"]) == ("active", None) and league["champion_team_id"]
    assert admin.get(f"/l/{FINISHED}/table").status_code == 404                                    # still not theirs
    sign_in(admin, COMMISSIONER)
    assert "opened again by the person who runs this site" in text_of(admin.get(f"/l/{FINISHED}/history"))
    for page in ("", "table", "fixtures", "rules", "manage/", "moves"):
        assert admin.get(f"/l/{FINISHED}/{page}").status_code == 200, page
    leagues.close(FINISHED, COMMISSIONER, league["champion_team_id"], NOW["friday"])
    after = everything_in(FINISHED)
    changed = {table for table in before if before[table] != after[table]}
    assert changed <= {"league_log", "league_invites"} and users.league(FINISHED)["status"] == "complete"


# ── Pictures ─────────────────────────────────────────────────────────────────

def a_zip(**files):
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w") as archive:
        for name, data in files.items():
            archive.writestr(name.replace("__", "/").replace("_", "."), data)
    content.seek(0)
    return content


def test_uploading_pictures(admin, art_folder):  # noqa: F811
    files = a_zip(players__chovy_webp=WEBP, players__nobody_webp=WEBP, teams__gen_webp=WEBP, players__notes_txt=b"hello")
    answer = admin.post("/site/pictures", data={"file": (files, "pictures.zip")}, content_type="multipart/form-data")
    page = text_of(answer)
    assert answer.status_code == 200 and "2 pictures saved" in page and "2 left out" in page and "players/nobody.webp" in page
    assert (art_folder / "players" / "chovy.webp").read_bytes() == WEBP
    assert "1 player photo, 1 team logo" in text_of(admin.get("/site/pictures"))
    answer = admin.post("/site/pictures", data={"file": (io.BytesIO(b"no zip"), "x.zip")}, content_type="multipart/form-data")
    assert "not a zip file" in text_of(admin.get(answer.location))


def test_without_a_folder_for_pictures(admin):
    assert "There is no folder" in text_of(admin.get("/site/pictures"))
    answer = admin.post("/site/pictures", data={"file": (a_zip(teams__gen_webp=WEBP), "x.zip")}, content_type="multipart/form-data")
    assert "ART_FOLDER" in text_of(admin.get(answer.location))


# ── Jobs and backups ─────────────────────────────────────────────────────────
# First with stand-ins for services/jobs.py and services/backups.py, to have every kind of answer on the page.

class SomeJobs:
    JOBS = {"results": {}, "backup": {}}
    busy = False
    started = []

    def overview(self):
        words = {"what": "Does its work.", "how_often": "Every day"}
        run = {"started_at": NOW["friday"], "status": "failed"}
        return [{"job": "results", "title": "Results", **words, "last": run, "last_good": None, "is_running": False,
                 "problem": "Leaguepedia can't be reached."},
                {"job": "backup", "title": "Backup", **words, "last": None, "last_good": None, "is_running": False, "problem": None}]

    def problems(self):
        return ["The jobs have not run for more than half an hour."]

    def history(self, how_many):
        return [{"job": "results", "started_at": NOW["friday"], "status": "failed", "detail": "Leaguepedia can't be reached."},
                {"job": "gone", "started_at": NOW["friday"], "status": "ok", "detail": ""}]

    def can_fetch(self, competition):
        return True

    def start(self, job, competition_id=None):
        if not self.busy:
            self.started.append((job, competition_id))
        return not self.busy


@pytest.fixture
def some_jobs(admin, monkeypatch):
    from blueprints import site as site_pages
    jobs = SomeJobs()
    jobs.started = []
    monkeypatch.setattr(site_pages, "jobs", jobs)
    copies = [{"name": "rifty-20270514-030000.db", "made_at": "2027-05-14T03:00:00Z", "bytes": 1_234_567}]
    monkeypatch.setattr(site_pages.backups, "listing", lambda: copies, raising=False)
    monkeypatch.setattr(site_pages.backups, "download", lambda name: io.BytesIO(b"PK") if name == copies[0]["name"] else None,
                        raising=False)
    return jobs


def test_the_jobs_page(admin, some_jobs):
    page = text_of(admin.get("/site/jobs"))
    assert "half an hour" in page and "Leaguepedia can't be reached." in page and "Has not run yet" in page
    first = text_of(admin.get("/site/"))
    assert "half an hour" in first and "Results: the last run had a problem" in first
    assert "Started" in send(admin, "jobs/results")
    assert "being fetched now" in send(admin, "competitions/2/fetch")
    assert some_jobs.started == [("results", None), ("results", 2)]
    some_jobs.busy = True
    assert "Another job is running" in send(admin, "jobs/results") and "already" in send(admin, "competitions/2/fetch")
    assert admin.post("/site/jobs/nonsense").status_code == 404


def test_the_backups_page(admin, some_jobs):
    page = admin.get("/site/backups")
    assert "1.2 MB" in page.text and "Started" in send(admin, "jobs/backup") and some_jobs.started == [("backup", None)]
    answer = admin.get("/site/backups/rifty-20270514-030000.db")
    assert answer.data == b"PK" and answer.headers["Content-Disposition"].endswith("rifty-20270514-030000.db.zip")
    assert admin.get("/site/backups/app.py").status_code == 404
    sign_in(admin, COMMISSIONER)
    for address in ("/site/jobs", "/site/backups", "/site/backups/rifty-20270514-030000.db"):
        assert admin.get(address).status_code == 404


def test_the_real_jobs_and_backups_behind_the_pages(admin, at_once):
    assert "Has not run yet" in text_of(admin.get("/site/jobs")) and "None yet" in text_of(admin.get("/site/backups"))
    assert "Started" in send(admin, "jobs/league_work") and "Started" in send(admin, "jobs/backup")
    page = text_of(admin.get("/site/jobs"))
    assert "looked after." in page and "MB, checked." in page and "Had a problem" not in page
    address = re.search(r'href="(/site/backups/[^"]+)"', admin.get("/site/backups").text)[1]
    answer = admin.get(address)
    assert answer.status_code == 200 and set(zipfile.ZipFile(io.BytesIO(answer.data)).namelist()) == {
        address.rsplit("/", 1)[1], "HOW-TO-RESTORE.txt"}


def test_a_job_that_fails_is_seen_on_the_first_page(admin, at_once, monkeypatch):
    from services import weeks

    def broken(league_id, now):
        raise weeks.WeekError("These weeks can't be closed.")
    monkeypatch.setattr(weeks, "close_due", broken)
    send(admin, "jobs/league_work")
    assert "Leagues: the last run had a problem" in text_of(admin.get("/site/"))
    assert "These weeks can't be closed." in text_of(admin.get("/site/jobs"))


def test_the_fetch_button_is_there_if_there_is_a_source(admin):
    send(admin, "competitions", **NEW)
    number = pro.competition_named("LEC", 2027, "Summer")["id"]
    address = f"/site/competitions/{number}"
    assert "Fetch the results now" not in admin.get(address).text
    send(admin, "labels", source="oracle", label="LEC|2027|Summer", competition_id=number)
    assert "Fetch the results now" not in admin.get(address).text        # a file is uploaded, not fetched
    send(admin, "labels", source="leaguepedia", label="LEC/2027 Season/Summer Season", competition_id=number)
    assert "Fetch the results now" in admin.get(address).text


def test_a_file_that_is_uploaded_during_a_draft_says_why_it_waits(admin):
    from services import draft
    send(admin, "competitions", **NEW)
    number = pro.competition_named("LEC", 2027, "Summer")["id"]
    send(admin, "labels", source="oracle", label="LEC|2027|Summer", competition_id=number)
    db.query("INSERT INTO league_competitions (league_id, competition_id, position) VALUES (?, ?, 2)", (EMPTY, number))
    db.query("INSERT INTO drafts (id, league_id, status) VALUES (900, ?, 'running')", (EMPTY,))
    db.query("INSERT INTO draft_events (league_id, draft_id, version, at_ms, kind) VALUES (?, 900, 1, ?, 'started')",
             (EMPTY, draft.now_ms()))
    page = text_of(upload(admin, a_game()))
    assert "Nothing was stored: A league is drafting from this competition." in page and "0 new games" in page
    assert not db.one("SELECT 1 FROM pro_games WHERE source_game_id = 'g1'")
