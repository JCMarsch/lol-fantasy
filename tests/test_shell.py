"""The shell: starting up, signing in and out, your account, protection, error pages, pictures, /healthz."""

import re
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from flask import abort, g, render_template_string

import app as app_module
import helpers
from blueprints import auth
from blueprints._league import league_blueprint
from database import connection as db
from database import users
from scripts import create_admin
from tests import website
from tests.website import COMMISSIONER, MANAGER, PASSWORD, STRANGER, WATCHER, sign_in

PROJECT = Path(__file__).resolve().parent.parent


def log_in(client, username="stranger", password=PASSWORD, address="10.0.0.1", **kwargs):
    return client.post("/login", data={"username": username, "password": password},
                       headers={"X-Forwarded-For": address}, **kwargs)


# ── Starting ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("key", ["", "short", "change-me-to-a-long-random-string", "a" * 64, "abcabcabc" * 6])
def test_no_start_without_a_good_secret_key(key):
    with pytest.raises(SystemExit, match="SECRET_KEY"):
        app_module.check_secret_key(key)


def test_a_good_secret_key_is_used(app):
    key = "0123456789abcdef" * 4
    assert app_module.check_secret_key(key) == key


def test_no_start_on_the_old_database(old_season, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(old_season / "old.db"))
    with pytest.raises(SystemExit, match="not a v2 database"):
        app_module.create_app()


def test_the_problem_is_said_in_one_sentence(tmp_path):
    """As the server starts it: a fresh Python, no SECRET_KEY. Number 3 tells gunicorn not to try again."""
    settings = {"PATH": "/usr/bin:/bin", "DATABASE_PATH": str(tmp_path / "x.db"), "SECRET_KEY": "",
                "PYTHONPATH": ":".join(sys.path)}
    run = subprocess.run([sys.executable, "-c", "import app"], cwd=PROJECT, env=settings, capture_output=True, text=True)
    assert run.returncode == 3 and run.stderr.startswith("SECRET_KEY is missing") and "Traceback" not in run.stderr


def test_every_blueprint_file_is_on_the_list():
    """A new file that nobody added to BLUEPRINTS would silently have no pages."""
    files = {path.stem for path in (PROJECT / "blueprints").glob("*.py") if not path.stem.startswith("_")}
    assert files <= set(app_module.BLUEPRINTS)


# ── Signing in ───────────────────────────────────────────────────────────────

def test_sign_in_and_out(client):
    assert client.get("/leagues").status_code == 302
    answer = log_in(client)
    assert answer.status_code == 302 and answer.location == "/"
    assert client.get("/leagues").status_code == 200
    assert client.post("/logout").location == "/login"
    assert client.get("/leagues").status_code == 302


def test_capitals_in_the_username_do_not_matter(client):
    assert log_in(client, "Stranger").status_code == 302


@pytest.mark.parametrize("username, password", [("stranger", "wrong"), ("nobody", PASSWORD), ("", "")])
def test_a_wrong_name_and_a_wrong_password_get_the_same_answer(client, username, password):
    answer = log_in(client, username, password)
    assert answer.status_code == 401 and "don&#39;t match" in answer.text


def test_the_form_can_be_missing_everything(client):
    assert client.post("/login").status_code == 401


def test_only_looking_at_the_login_page_is_no_failed_try(client):
    """Link previews and uptime checks send HEAD. Each used to count as a wrong password."""
    assert [client.head("/login").status_code for _ in range(7)] == [200] * 7
    assert log_in(client, address="127.0.0.1").status_code == 302


def test_the_cookie_holds_two_numbers(client):
    log_in(client)
    with client.session_transaction() as cookie:
        kept = {key: value for key, value in cookie.items() if not key.startswith("_")}
        assert kept == {"user_id": STRANGER, "session_version": 1}


def test_the_cookie_is_well_protected(client):
    cookie = log_in(client).headers["Set-Cookie"]
    assert all(word in cookie for word in ("Secure", "HttpOnly", "SameSite=Lax", "Expires="))


def test_back_to_the_page_you_wanted(client):
    asked = client.get("/me?tab=1")
    assert asked.location == "/login?next=/me?tab%3D1"
    assert log_in_at(client, asked.location).location == "/me?tab=1"


def log_in_at(client, address):
    return client.post(address, data={"username": "stranger", "password": PASSWORD})


@pytest.mark.parametrize("bad", ["https://evil.example", "//evil.example", "/\\evil.example", "/%09/evil.example",
                                 "/%0a/evil.example", "javascript:alert(1)", "evil"])
def test_a_link_cannot_send_you_to_another_site(client, bad):
    assert log_in_at(client, f"/login?next={bad}").location == "/"


def test_a_sent_form_does_not_become_the_page_you_return_to(client):
    assert client.post("/me/details").location == "/login"


# ── Waiting after failed tries ───────────────────────────────────────────────

def fail(client, times, username="stranger", address="10.0.0.1"):
    return [log_in(client, username, "wrong", address).status_code for _ in range(times)]


def test_five_tries_for_a_name_then_you_wait(client, set_clock):
    set_clock(2027, 4, 1, 12, 0, 0)
    # From five addresses, so that only the name can be the reason.
    for number in range(5):
        assert fail(client, 1, address=f"10.0.0.{number}") == [401]
    blocked = log_in(client, address="10.0.0.9")                     # even with the right password
    assert blocked.status_code == 429 and "Wait 1 minute," in blocked.text
    set_clock(2027, 4, 1, 12, 0, 59)
    assert log_in(client, address="10.0.0.9").status_code == 429
    set_clock(2027, 4, 1, 12, 1, 0)
    assert log_in(client, address="10.0.0.9").status_code == 302


def test_many_guesses_at_the_same_moment_get_five_tries_together(app):
    ready = threading.Barrier(16)

    def guess(number):
        client = app.test_client()
        ready.wait()
        return log_in(client, "stranger", "wrong", address=f"10.0.1.{number}").status_code

    with ThreadPoolExecutor(16) as pool:
        answers = list(pool.map(guess, range(16)))
    assert (answers.count(401), answers.count(429)) == (5, 11)


def test_five_tries_from_an_address_then_it_waits(client, set_clock):
    set_clock(2027, 4, 1, 12, 0)
    for number in range(5):
        assert fail(client, 1, username=f"guess{number}") == [401]
    assert log_in(client).status_code == 429
    assert log_in(client, address="10.0.0.2").status_code == 302     # everybody else can still get in


def test_the_wait_grows_to_a_quarter_of_an_hour(client, set_clock):
    now = datetime(2027, 4, 1, 12, 0, tzinfo=timezone.utc)
    set_clock(2027, 4, 1, 12, 0)
    fail(client, 5)
    waits = []
    for _ in range(7):
        wait = auth._wait_left(("name", "stranger"), now)
        waits.append(wait.total_seconds() / 60)
        now += wait
        set_clock(now.year, now.month, now.day, now.hour, now.minute)
        assert fail(client, 1) == [401]
    assert waits == [1, 2, 4, 8, 15, 15, 15]


def test_signing_in_does_not_give_an_address_free_guesses(client, set_clock):
    """Somebody with an account of his own must not be able to reset the count by signing in to it."""
    set_clock(2027, 4, 1, 12, 0)
    for number in range(4):
        fail(client, 1, username=f"guess{number}")
        assert log_in(client, "watcher").status_code == 302
        client.post("/logout")
    fail(client, 1, username="guess9")
    assert log_in(client).status_code == 429


def test_friends_in_one_house_do_not_hold_each_other_up(client, set_clock):
    """Same address, a few slips earlier on: signing in must not start a new wait for the next person."""
    set_clock(2027, 4, 1, 12, 0)
    for number in range(5):
        fail(client, 1, username=f"slip{number}")
    set_clock(2027, 4, 1, 12, 1)
    assert log_in(client, "watcher").status_code == 302
    client.post("/logout")
    assert log_in(client, "stranger").status_code == 302


def test_old_failures_are_forgotten(client, set_clock):
    set_clock(2027, 4, 1, 12, 0)
    fail(client, 5)
    set_clock(2027, 4, 1, 13, 1)
    assert fail(client, 4) == [401] * 4
    assert log_in(client).status_code == 302
    assert ("name", "stranger") not in auth._failures


# ── Your account ─────────────────────────────────────────────────────────────

NEW = "an even longer password"


def change_password(client, current=PASSWORD, new=NEW, again=NEW):
    return client.post("/me/password", follow_redirects=True, data={
        "current_password": current, "new_password": new, "new_password_again": again})


def test_a_new_password_signs_out_the_other_devices(app):
    phone, laptop = app.test_client(), app.test_client()
    log_in(phone), log_in(laptop)
    assert "Password changed" in change_password(phone).text
    assert phone.get("/me").status_code == 200
    assert laptop.get("/me").status_code == 302
    assert log_in(laptop).status_code == 401 and log_in(laptop, password=NEW).status_code == 302


@pytest.mark.parametrize("wrong, sentence", [
    ({"current": "nope"}, "not right"), ({"new": "short", "again": "short"}, "at least 8"), ({"again": "other one"}, "not the same")])
def test_a_password_that_is_not_changed(client, wrong, sentence):
    log_in(client)
    assert sentence in change_password(client, **wrong).text
    assert users.get(STRANGER)["session_version"] == 1


def details(client, username="stranger", display_name="Stranger", time_zone="Europe/Paris"):
    return client.post("/me/details", follow_redirects=True, data={
        "username": username, "display_name": display_name, "time_zone": time_zone})


def test_details(client):
    log_in(client)
    assert "Saved." in details(client, display_name="Zoé <b>").text
    person = users.get(STRANGER)
    assert (person["display_name"], person["time_zone"]) == ("Zoé <b>", "Europe/Paris")
    assert "<b>" not in client.get("/me").text.split("<h1>")[1].split("</h1>")[0]


@pytest.mark.parametrize("wrong, sentence", [
    ({"username": "WATCHER"}, "already uses"), ({"username": " "}, "1 to 40"), ({"display_name": "x" * 41}, "1 to 40"),
    ({"time_zone": "Mars/Base"}, "time zone")])
def test_details_that_are_refused(client, wrong, sentence):
    log_in(client)
    before = tuple(users.get(STRANGER))
    assert sentence in details(client, **wrong).text
    assert tuple(users.get(STRANGER)) == before


def test_a_time_zone_that_is_not_on_the_list_is_kept(client):
    db.query("UPDATE users SET time_zone = 'UTC' WHERE id = ?", (STRANGER,))
    log_in(client)
    assert '<option value="UTC" selected>' in client.get("/me").text


# ── Leagues in the header, and the first page ────────────────────────────────

def test_my_leagues_shows_only_mine(client):
    sign_in(client, COMMISSIONER)
    page = client.get("/leagues").text
    assert "Secret2" in page and "Secret3" not in page and "You run it" in page and "Playing" in page
    sign_in(client, WATCHER)
    page = client.get("/leagues").text
    assert "Finished" in page and "You have no team here" in page
    assert page.index("Playing") < page.index("Finished")


@pytest.fixture
def shell_only(app, monkeypatch):
    """The website with only accounts and the list of leagues, so that these tests can bring their own small pages."""
    monkeypatch.setattr(app_module, "BLUEPRINTS", ["auth", "leagues"])
    return app_module.create_app()


def test_nobody_in_no_league_sees_a_switcher(shell_only):
    client = shell_only.test_client()
    sign_in(client, STRANGER)
    page = client.get("/", follow_redirects=True).text
    assert "Waiting for an invite?" in page and 'data-open="leagues"' not in page


def test_one_running_league_opens_at_once(shell_only):
    bp = league_blueprint("week", __name__)
    bp.add_url_rule("/", "index", lambda: "this week")
    shell_only.register_blueprint(bp)
    client = shell_only.test_client()
    sign_in(client, WATCHER)                                         # in league 2, and in the finished league 1
    assert client.get("/").location == "/l/2/"
    sign_in(client, STRANGER)
    assert client.get("/").location == "/leagues"


HEADER_PAGE = """{% extends "base.html" %}{% set tab = "league" %}{% set page = "table" %}
                 {% block content %}Hello{% endblock %}"""


def test_the_header_of_a_league(shell_only):
    """The tabs that exist, the ones that are lit, the league's name and the second row."""
    for name, function in (("table", "index"), ("manage", "index"), ("draft", "room")):
        bp = league_blueprint(name, __name__)
        bp.add_url_rule(f"/{name}", function, lambda: render_template_string(HEADER_PAGE))
        shell_only.register_blueprint(bp)
    client = shell_only.test_client()

    sign_in(client, COMMISSIONER)
    html = client.get("/l/2/table").text
    assert "Secret2" in html and html.count('aria-current="page"') == 2
    assert ">Admin<" in html and ">Draft<" not in html               # the season has begun
    assert ">Players<" not in html                                   # not built in this small site
    sign_in(client, MANAGER)
    assert ">Admin<" not in client.get("/l/2/table").text
    sign_in(client, website.NEW_COMMISSIONER)
    assert ">Draft<" in client.get("/l/4/table").text


# ── Protection ───────────────────────────────────────────────────────────────

@pytest.fixture
def protected(app):
    app.config["WTF_CSRF_ENABLED"] = True
    return app.test_client()


def test_a_form_without_the_token_is_refused(protected):
    sign_in(protected, STRANGER)
    for address in ("/me/details", "/me/password", "/logout"):
        assert protected.post(address).status_code == 400
    assert "out of date" in protected.post("/logout").text
    assert protected.get("/me").status_code == 200                   # still signed in


def test_every_form_is_covered_by_the_protection(app, protected):
    """Without a token no form may do anything, whoever sends it."""
    sign_in(protected, COMMISSIONER)
    for rule, method in website.pages(app):
        if method == "POST":
            address = website.fill_in(rule, website.values_for(2))
            assert protected.post(address).status_code == 400, address


def test_a_form_from_our_own_page_goes_through(protected):
    page = protected.get("/login", base_url="https://localhost").text
    token = re.search(r'name="csrf_token" value="([^"]+)"', page)[1]
    answer = protected.post("/login", base_url="https://localhost", headers={"Referer": "https://localhost/login"},
                            data={"username": "stranger", "password": PASSWORD, "csrf_token": token})
    assert answer.status_code == 302


def test_a_script_sends_the_token_in_a_header(protected):
    sign_in(protected, STRANGER)
    token = re.search(r'name="csrf-token" content="([^"]+)"', protected.get("/me").text)[1]
    assert protected.post("/logout", json={}, headers={"X-CSRFToken": token}).status_code == 302


@pytest.mark.parametrize("address", ["/login", "/me", "/nothing", "/healthz", "/static/css/base.css"])
def test_security_headers_on_everything(client, address):
    sign_in(client, STRANGER)
    headers = client.get(address).headers
    policy = headers["Content-Security-Policy"]
    assert "default-src 'self'" in policy and "unsafe" not in policy and "frame-ancestors 'none'" in policy
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert (headers.get("Cache-Control") == "no-store") == (not address.startswith("/static/"))


def test_https_is_remembered_only_when_it_is_https(client):
    assert "Strict-Transport-Security" not in client.get("/login").headers
    assert "Strict-Transport-Security" in client.get("/login", headers={"X-Forwarded-Proto": "https"}).headers


def test_the_service_worker_stores_only_static_files():
    script = (PROJECT / "static" / "sw.js").read_text(encoding="utf-8")
    code = re.sub(r"//.*", "", script)
    assert 'startsWith("/static/")' in code and "if (!isOurStaticFile(event.request)) return;" in code
    assert "rifty-v1" not in code and "caches.delete" in code        # the old copies go away


# ── Error pages and /healthz ─────────────────────────────────────────────────

@pytest.mark.parametrize("code", sorted(app_module.ERRORS))
def test_error_pages(app, code):
    app.add_url_rule("/broken", "broken", lambda: abort(code))
    answer = app.test_client().get("/broken")
    assert answer.status_code == code and app_module.ERRORS[code][0].replace("'", "&#39;") in answer.text


def test_a_crash_shows_a_page_that_needs_no_database(app, monkeypatch):
    app.config["PROPAGATE_EXCEPTIONS"] = False
    app.add_url_rule("/crash", "crash", lambda: db.one("SELECT * FROM users"))
    client = app.test_client()
    monkeypatch.setenv("DATABASE_PATH", "/nowhere/at/all.db")
    answer = client.get("/crash")
    assert answer.status_code == 500 and "Our mistake" in answer.text and "nowhere" not in answer.text


def test_healthz(client, monkeypatch, tmp_path):
    assert client.get("/healthz").json == {"ok": True}               # why it is red is tested in test_jobs.py
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "missing" / "gone.db"))
    answer = client.get("/healthz")
    assert answer.status_code == 503 and answer.json == {"ok": False}
    with client.session_transaction() as cookie:                     # the admin looks at it in his own browser
        cookie["user_id"], cookie["session_version"] = STRANGER, 1
    assert client.get("/healthz").status_code == 503


# ── Pictures ─────────────────────────────────────────────────────────────────

@pytest.fixture
def pictures(tmp_path, monkeypatch):
    for name in ("champions/Jhin", "players/chovy", "teams/T1"):
        file = tmp_path / "art" / f"{name}.webp"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"not really a picture")
    (tmp_path / "secret.txt").write_text("secret")
    monkeypatch.setenv("ART_FOLDER", str(tmp_path / "art"))


def switch_art(on):
    db.query("INSERT OR REPLACE INTO site_settings (key, value) VALUES ('show_art', ?)", ("1" if on else "0",))


def art_html(app, *args):
    with app.test_request_context():
        g.user = None
        return str(helpers.art(*args))


def test_art_is_on_until_somebody_switches_it_off(app, pictures, client):
    sign_in(client, STRANGER)
    switch_art(False)
    assert "<img" not in art_html(app, "champions", "Jhin") and "plain" in art_html(app, "champions", "Jhin")
    assert client.get("/art/champions/Jhin.webp").status_code == 404
    db.query("DELETE FROM site_settings WHERE key = 'show_art'")
    assert 'src="/art/champions/Jhin.webp"' in art_html(app, "champions", "Jhin", 58, 24)
    assert 'data-vars="--fx:58;--fy:24"' in art_html(app, "champions", "Jhin", 58, 24)
    assert "<img" not in art_html(app, "champions", "Nobody")        # no such file: the plain field
    assert client.get("/art/champions/Jhin.webp").status_code == 200


def test_without_a_folder_there_is_no_art(app):
    switch_art(True)
    assert "<img" not in art_html(app, "champions", "Jhin")


def test_photos_and_logos_are_behind_the_login(client, pictures):
    switch_art(True)
    assert client.get("/art/champions/Jhin.webp").status_code == 200
    assert client.get("/art/players/chovy.webp").status_code == 302
    assert client.get("/art/teams/T1.webp").status_code == 302
    for detour in ("/art/champions/../players/chovy.webp", "/art/champions/%2e%2e/players/chovy.webp"):
        assert client.get(detour).status_code == 404
    sign_in(client, STRANGER)
    photo = client.get("/art/players/chovy.webp")
    assert photo.status_code == 200
    assert "private" in photo.headers["Cache-Control"] and "public" not in photo.headers["Cache-Control"]
    for bad in ("/art/players/../../secret.txt", "/art/../secret.txt", "/art/other/x.webp", "/art/players/%2e%2e/%2e%2e/secret.txt"):
        assert client.get(bad).status_code == 404


def test_no_artwork_is_in_the_repository():
    listed = subprocess.run(["git", "ls-files", "static"], cwd=PROJECT, capture_output=True, text=True).stdout.split()
    pictures = [name for name in listed if re.search(r"\.(webp|jpe?g|png|gif|avif)$", name)]
    assert [name for name in pictures if not name.startswith("static/icons/")] == []


# ── Small helpers ────────────────────────────────────────────────────────────

def test_no_two_teams_of_a_league_look_the_same():
    kits = [helpers.kit_at(place) for place in range(50)]
    assert len(set(kits)) == 50
    assert len({colour for colour, _ in kits[:8]}) == 8


def test_every_kit_and_icon_exists():
    css = (PROJECT / "static" / "css" / "base.css").read_text(encoding="utf-8")
    icons = (PROJECT / "static" / "img" / "icons.svg").read_text(encoding="utf-8")
    assert all(re.search(rf"\.kit-{colour}\s", css) for colour in helpers.COLOURS)
    assert all(f'id="badge-{badge}"' in icons for badge in helpers.BADGES)
    used = {key for key, _, _ in helpers.TABS}
    for path in (PROJECT / "templates").rglob("*.html"):
        used |= set(re.findall(r'\bicon\("([\w-]+)"', path.read_text(encoding="utf-8")))
    assert [name for name in used if f'id="i-{name}"' not in icons] == []


def test_times_are_shown_in_your_own_time_zone(app):
    with app.test_request_context():
        g.user = None
        assert helpers.when("2027-07-14T17:40:00Z") == "Wed 14 Jul, 18:40"           # UK summer time
        g.user = {"time_zone": "Asia/Seoul"}
        assert helpers.when("2027-07-14T17:40:00Z") == "Thu 15 Jul, 02:40"
        assert helpers.when(None) == helpers.day(None) == ""
        assert helpers.day("2027-05-04") == "Tue 4 May"


def test_utc_text_has_the_stored_shape():
    seoul = timezone(timedelta(hours=9))
    assert helpers.utc_text(datetime(2027, 1, 13, 8, 5, 9, 123, tzinfo=seoul)) == "2027-01-12T23:05:09Z"


# ── The first admin ──────────────────────────────────────────────────────────

def test_create_admin(app):
    client = app.test_client()
    assert "made" in create_admin.make_admin("owner", PASSWORD)
    assert users.by_name("owner")["is_site_admin"] == 1
    assert log_in(client, "owner").status_code == 302


def test_create_admin_lets_you_back_in(app):
    phone = app.test_client()
    log_in(phone)
    assert "new password" in create_admin.make_admin("STRANGER", NEW)
    person = users.get(STRANGER)
    assert person["is_site_admin"] == 1 and person["session_version"] == 2
    assert phone.get("/me").status_code == 302
    assert log_in(phone, password=NEW).status_code == 302


def test_create_admin_does_all_or_nothing(app, monkeypatch):
    before = tuple(users.get(STRANGER))
    monkeypatch.setattr(users, "make_site_admin", lambda user_id: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        create_admin.make_admin("stranger", NEW)
    assert tuple(users.get(STRANGER)) == before


def test_create_admin_asks_for_a_real_password(monkeypatch):
    answers = iter(["short"])
    monkeypatch.setattr(create_admin.getpass, "getpass", lambda prompt: next(answers))
    with pytest.raises(SystemExit, match="at least 8"):
        create_admin.ask_password()
    answers = iter([PASSWORD, "something else"])
    with pytest.raises(SystemExit, match="not the same"):
        create_admin.ask_password()


# ── People in the database ───────────────────────────────────────────────────

def test_a_name_can_be_taken_once(site):
    first = users.create("Zed", "hash", "Zed", "2027-01-01T00:00:00Z")
    assert users.get(first)["display_name"] == "Zed"
    assert users.create("zed", "hash", "Other", "2027-01-01T00:00:00Z") is None


def test_another_database_error_is_not_hidden(site):
    with pytest.raises(sqlite3.IntegrityError):
        users.create("new", None, "New", "2027-01-01T00:00:00Z")


def test_unread_messages_are_counted_per_person(app):
    assert users.unread_count(COMMISSIONER) == 1
    assert users.unread_count(MANAGER) == 0


def test_leagues_of_counts_teams_and_place(app):
    rows = {row["id"]: row for row in users.leagues_of(MANAGER)}
    assert rows[2]["teams"] == 2 and rows[2]["team_place"] == 1 and rows[2]["team_name"] == "Secret2-1"
    assert 3 not in rows
