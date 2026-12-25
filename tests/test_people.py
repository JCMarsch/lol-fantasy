"""Accounts, messages and a manager's own team, through the real website."""

import re

import pytest

import helpers
from database import connection as db
from database import messages, users
from services import accounts, draft, league_people, leagues, matchups, moves, notify, rosters, rules, weeks
from tests.season_2027 import EMPTY, FINISHED, NOW, RUNNING
from tests.test_leagues import KICK_OFF, fill_up, make, summer  # noqa: F401
from tests.test_manage import browser, text_of  # noqa: F401
from tests.test_pictures import art_folder, put  # noqa: F401
from tests.website import (COMMISSIONER, MANAGER, NEW_COMMISSIONER, PASSWORD, SITE_ADMIN, STRANGER, WATCHER, sign_in, sign_out)

FRIDAY = NOW["friday"]
GOOD = {"display_name": "Robin", "username": "robin", "password": "three small words", "password_again": "three small words",
        "time_zone": "Europe/Paris"}


@pytest.fixture
def link(season):
    """An invite to start a team in the new league."""
    return league_people.invite_link(EMPTY, None, NEW_COMMISSIONER, FRIDAY)


def inbox_of(user_id):
    """[(kind, message, link)], the newest first."""
    return [(row["kind"], row["message"], row["link"]) for row in messages.latest(user_id, 100)]


def clear_inboxes():
    db.query("DELETE FROM notifications  -- all leagues")


# ── Making an account ────────────────────────────────────────────────────────

def test_from_the_link_to_an_account_to_the_league(browser, link):
    first = browser.get(f"/join/{link}")
    assert first.status_code == 302 and first.location.startswith("/login")
    login = browser.get(first.location)
    assert "You have an invite" in text_of(login) and "New League" not in text_of(login)
    address = re.search(r'href="(/join/[^"]+/account)"', login.text)[1]
    assert browser.get(address).status_code == 200

    answer = browser.post(address, data=GOOD)
    assert answer.status_code == 302 and answer.location == f"/join/{link}"
    robin = users.by_name("ROBIN")
    assert (robin["display_name"], robin["time_zone"], robin["is_site_admin"]) == ("Robin", "Europe/Paris", 0)
    assert "New League" in text_of(browser.get(answer.location))
    browser.post(answer.location, data={"team_name": "Late to the Party"})
    assert users.membership(EMPTY, robin["id"])["fantasy_team_id"]


def test_somebody_with_an_account_signs_in_and_joins(browser, link):
    next_page = browser.get(f"/join/{link}").location
    answer = browser.post(next_page, data={"username": "stranger", "password": PASSWORD})
    if answer.status_code == 401:                                    # the season's people have no real password
        db.query("UPDATE users SET password_hash = ? WHERE id = ?", (accounts.generate_password_hash(PASSWORD), STRANGER))
        answer = browser.post(next_page, data={"username": db.one("SELECT username FROM users WHERE id = ?", (STRANGER,))[0],
                                               "password": PASSWORD})
    assert answer.location == f"/join/{link}"


@pytest.mark.parametrize("spoil", ["made up", "too old", "used up", "season runs", "full"])
def test_without_a_link_that_works_there_is_no_account(browser, link, spoil, set_clock):
    if spoil == "made up":
        link = "not-a-link-of-ours"
    elif spoil == "too old":
        set_clock(2027, 7, 1)
    elif spoil == "used up":
        db.query("UPDATE league_invites SET uses_left = 0 WHERE league_id = ?", (EMPTY,))
    elif spoil == "season runs":
        db.query("UPDATE leagues SET status = 'drafting' WHERE id = ?", (EMPTY,))
    else:
        db.query("UPDATE leagues SET max_teams = 2 WHERE id = ?", (EMPTY,))
        for name in ("One", "Two"):
            league_people.add_team(EMPTY, name)
    before = len(users.everybody())
    page = browser.get(f"/join/{link}/account")
    assert "doesn't work any more" in text_of(page) and 'name="password"' not in page.text
    assert "New League" not in page.text
    assert browser.post(f"/join/{link}/account", data=GOOD).status_code == 400
    assert len(users.everybody()) == before
    assert "invite link doesn't work any more" in text_of(browser.get(f"/login?next=/join/{link}"))


def test_there_is_no_open_registration(browser):
    page = browser.get("/login").text
    assert "/account" not in page and "make an account" not in page.lower()
    for address in ("/register", "/signup", "/sign-up"):
        assert browser.get(address).status_code == 404
    assert browser.get("/account").location == "/login?next=/account"        # an old bookmark. It makes nothing


@pytest.mark.parametrize("change, sentence", [
    ({"password": "short", "password_again": "short"}, "at least 8 characters"),
    ({"password": "password123", "password_again": "password123"}, "too easy to guess"),
    ({"username": "robin the first", "password": "Robin the First", "password_again": "Robin the First"}, "too easy to guess"),
    ({"password": "abababababab", "password_again": "abababababab"}, "too easy to guess"),
    ({"password_again": "three other words"}, "not the same"),
    ({"password": "x" * 300, "password_again": "x" * 300}, "at most 200"),
    ({"username": "  "}, "The username needs 1 to 40"),
    ({"username": "\u200b\u200b"}, "The username needs 1 to 40"),
    ({"display_name": "n" * 41}, "The name needs 1 to 40")])
def test_what_an_account_has_to_be(browser, link, change, sentence):
    answer = browser.post(f"/join/{link}/account", data={**GOOD, **change})
    assert answer.status_code == 400 and sentence in text_of(answer)
    assert GOOD["password"] not in answer.text and users.by_name("robin") is None


def test_a_taken_username_says_only_that(browser, link):
    taken = users.get(MANAGER)
    answer = browser.post(f"/join/{link}/account", data={**GOOD, "username": taken["username"].upper()})
    assert answer.status_code == 400 and "That username is taken" in text_of(answer)
    assert taken["display_name"] not in answer.text.replace(taken["username"].upper(), "")


def test_usernames_can_only_be_tried_a_few_times(browser, link):
    taken = {**GOOD, "username": users.get(MANAGER)["username"]}
    answers = [browser.post(f"/join/{link}/account", data=taken).status_code for _ in range(7)]
    assert answers == [400] * 5 + [429] * 2
    assert "Too many tries" in text_of(browser.post(f"/join/{link}/account", data=GOOD))
    assert users.by_name("robin") is None


def test_too_many_accounts_that_join_nothing(browser, link, monkeypatch):
    monkeypatch.setattr(accounts, "MOST_WITHOUT_A_LEAGUE", 1)
    assert browser.post(f"/join/{link}/account", data=GOOD).status_code == 302
    sign_out(browser)
    answer = browser.post(f"/join/{link}/account", data={**GOOD, "username": "robin2"})
    assert "Try again tomorrow" in text_of(answer)
    users_robin = users.by_name("robin")
    league_people.join(link, users_robin["id"], "Robin's team", FRIDAY)              # once Robin has joined, it goes on
    assert browser.post(f"/join/{link}/account", data={**GOOD, "username": "robin2"}).status_code == 302


def test_an_odd_time_zone_is_no_trouble(browser, link):
    browser.post(f"/join/{link}/account", data={**GOOD, "time_zone": "Moon/Base"})
    assert users.by_name("robin")["time_zone"] == "Europe/London"


def test_the_doors_show_no_photos_or_logos(browser, link, art_folder):  # noqa: F811
    put(art_folder, "champions/Jhin.jpg", "players/faker.webp", "teams/t1.webp")
    token = accounts.make_reset_link(MANAGER, SITE_ADMIN, FRIDAY)
    for address in ("/login", f"/login?next=/join/{link}", f"/join/{link}/account", "/join/nothing/account", f"/new-password/{token}"):
        page = browser.get(address)
        assert page.status_code == 200 and "/art/players/" not in page.text and "/art/teams/" not in page.text, address
        assert "/art/champions/Jhin.jpg" in page.text, address


def test_somebody_who_is_signed_in_makes_no_second_account(browser, link):
    sign_in(browser, STRANGER)
    before = len(users.everybody())
    assert browser.get(f"/join/{link}/account").status_code == 302
    assert browser.post(f"/join/{link}/account", data=GOOD).status_code == 302
    assert len(users.everybody()) == before


# ── A link for a new password ────────────────────────────────────────────────

NEW = {"password": "a whole new password", "password_again": "a whole new password"}


def make_link(browser, user_id=MANAGER):
    sign_in(browser, SITE_ADMIN)
    page = browser.post(f"/site/people/{user_id}/reset")
    sign_out(browser)
    return re.search(r"http://localhost(/new-password/[\w-]+)", page.text)[1]


def test_a_reset_link_works_once_and_signs_out_the_old_sessions(season_app):
    phone, desk = season_app.test_client(), season_app.test_client()
    sign_in(phone, MANAGER)
    assert phone.get("/me").status_code == 200
    address = make_link(desk)
    assert phone.get("/me").status_code == 200                                       # only making the link changes nothing

    assert users.get(MANAGER)["username"] in desk.get(address).text
    answer = desk.post(address, data=NEW)
    assert answer.location == "/" and desk.get("/me").status_code == 200
    assert phone.get("/me").status_code == 302                                       # the old session is over
    username = users.get(MANAGER)["username"]
    assert phone.post("/login", data={"username": username, "password": NEW["password"]}).status_code == 302
    sign_out(phone)
    assert phone.post(address, data=NEW).status_code == 400
    assert "doesn't work any more" in text_of(phone.get(address))


def test_a_reset_link_that_is_too_old_or_replaced(browser, set_clock):
    first = make_link(browser)
    second = make_link(browser)
    assert "doesn't work any more" in text_of(browser.get(first))
    assert "Choose a new password" in text_of(browser.get(second))
    set_clock(2027, 5, 16, 18)                                                       # 48 hours and a bit later
    assert "doesn't work any more" in text_of(browser.get(second))
    assert browser.post(second, data=NEW).status_code == 400


def test_a_new_password_has_to_be_a_good_one_here_too(browser):
    address = make_link(browser)
    assert browser.post(address, data={"password": "short", "password_again": "short"}).status_code == 400
    assert browser.post(address, data=NEW).status_code == 302                        # the link is still good


def test_the_database_does_not_hold_the_link(browser):
    token = make_link(browser).rsplit("/", 1)[1]
    row = db.one("SELECT * FROM password_resets")
    assert token not in str(tuple(row)) and row["made_by"] == SITE_ADMIN


def test_changing_the_password_ends_an_open_link(browser):
    address = make_link(browser)
    users.set_password(MANAGER, "x")
    assert "doesn't work any more" in text_of(browser.get(address))


# ── Messages: storing and choosing ───────────────────────────────────────────

def test_a_message_is_stored_once_for_each_key(site):
    notify.send([2, 3, 3], 2, "trade", "Hello", "/l/2/trades/1")
    notify.send([2], 2, "trade", "Hello", "/l/2/trades/1")
    assert len(inbox_of(2)) == 2 and len(inbox_of(3)) == 1
    for _ in range(3):
        notify.send_once([2, 3], 2, "week", "Won", "/l/2/", key="result:1")
    assert [message for _, message, _ in inbox_of(3)] == ["Won", "Hello"]


def test_a_kind_that_is_switched_off_does_not_arrive(browser):
    clear_inboxes()
    sign_in(browser, MANAGER)
    assert "Trades" in text_of(browser.get("/me"))
    browser.post("/me/messages", data={"move": "1", "week": "1"})
    assert notify.quiet_kinds(users.get(MANAGER)) == ["trade", "draft", "rules"]
    for kind in ("trade", "move", "draft", "week", "rules", "roster", "league", "playoffs"):
        notify.send([MANAGER], RUNNING, kind, kind, "/l/2/")
    assert {kind for kind, _, _ in inbox_of(MANAGER)} == {"move", "week", "roster", "league", "playoffs"}
    browser.post("/me/messages", data={kind: "1" for kind in notify.KINDS})
    assert notify.quiet_kinds(users.get(MANAGER)) == []


def test_a_message_that_cannot_be_stored_stops_nothing(site, monkeypatch):
    def broken(*args):
        db.query("INSERT INTO notifications (user_id, message, created_at) VALUES (2, 'half', 'x')")
        raise RuntimeError("no")
    monkeypatch.setattr(messages, "add", broken)
    with db.transaction():
        db.query("UPDATE users SET display_name = 'Kept' WHERE id = 2")
        notify.send([2], 2, "trade", "Hello", "/l/2/")
    assert users.get(2)["display_name"] == "Kept" and "half" not in [message for _, message, _ in inbox_of(2)]
    notify.send([12345], 2, "trade", "To nobody", "/l/2/")


# ── Email ────────────────────────────────────────────────────────────────────

@pytest.fixture
def post(monkeypatch):
    """What would be sent, without a thread and without a mail server."""
    monkeypatch.setenv("GMAIL_USER", "rifty@example.com")
    monkeypatch.setenv("GMAIL_PASSWORD", "secret")
    sent = []
    monkeypatch.setattr(notify, "_post", lambda address, text: sent.append((address, text)))
    return sent


def test_email_goes_only_to_those_who_want_it(browser, post):
    sign_in(browser, MANAGER)
    assert 'name="wants_email"' in browser.get("/me").text
    everything = {kind: "1" for kind in notify.KINDS}
    browser.post("/me/messages", data={**everything, "wants_email": "1", "email": "priya@example.com"})
    notify.send([MANAGER, COMMISSIONER], RUNNING, "trade", "An offer", "/l/2/")
    assert post == [("priya@example.com", "An offer")]
    browser.post("/me/messages", data={**everything, "email": "priya@example.com"})
    notify.send([MANAGER], RUNNING, "trade", "Another", "/l/2/")
    assert len(post) == 1


@pytest.mark.parametrize("email", ["", "nobody", "a@b", "a b@example.com", "a@example.com\nBcc: x@example.com", "a@" + "x" * 300 + ".com"])
def test_an_address_that_is_none(browser, post, email):
    sign_in(browser, MANAGER)
    before = tuple(users.get(MANAGER))
    browser.post("/me/messages", data={"wants_email": "1", "email": email})
    assert tuple(users.get(MANAGER)) == before


def test_without_the_settings_nobody_is_asked_and_nothing_is_sent(browser, monkeypatch):
    monkeypatch.setattr(notify, "_post", lambda *args: pytest.fail("an email was sent"))
    db.query("UPDATE users SET email = 'priya@example.com', wants_email = 1 WHERE id = ?", (MANAGER,))
    sign_in(browser, MANAGER)
    assert 'name="wants_email"' not in browser.get("/me").text
    browser.post("/me/messages", data={"trade": "1", "email": "other@example.com"})
    assert users.get(MANAGER)["email"] == "priya@example.com"                        # what was there stays
    notify.send([MANAGER], RUNNING, "trade", "An offer", "/l/2/")


def test_no_email_about_something_that_was_undone(site, post):
    db.query("UPDATE users SET email = 'x@example.com', wants_email = 1 WHERE id = 2")
    with pytest.raises(ZeroDivisionError):
        with db.transaction():
            notify.send([2], 2, "trade", "Never", "/l/2/")
            1 / 0
    with db.transaction():
        try:
            with db.transaction():
                notify.send([2], 2, "trade", "Not this", "/l/2/")
                raise ValueError
        except ValueError:
            pass
        notify.send([2], 2, "trade", "But this", "/l/2/")
        assert post == []                                                            # not before everything is saved
    assert post == [("x@example.com", "But this")]


def test_a_mail_server_that_is_down_is_not_noticed(monkeypatch, caplog):
    """The thread goes on with the next one, and nobody's address ends up in the log."""
    monkeypatch.setenv("GMAIL_USER", "rifty@example.com")
    monkeypatch.setenv("GMAIL_PASSWORD", "secret")
    tried = []

    class Down:
        def __init__(self, *args, **kwargs):
            tried.append(kwargs["timeout"])
            if len(tried) == 2:
                raise SystemExit                                                     # stops the endless loop of the thread
            raise OSError("the mail server is down")
    monkeypatch.setattr(notify.smtplib, "SMTP_SSL", Down)
    for number in range(2):
        notify._waiting.put(("somebody@example.com", f"text {number}"))
    with pytest.raises(SystemExit):
        notify._send_what_waits()
    assert tried == [20, 20] and "could not be sent" in caplog.text and "somebody@" not in caplog.text


# ── The inbox ────────────────────────────────────────────────────────────────

def test_the_inbox_shows_opens_and_marks(browser):
    clear_inboxes()
    sign_in(browser, MANAGER)
    assert "Nothing waiting on you" in text_of(browser.get("/inbox"))
    notify.send([MANAGER], RUNNING, "trade", "Tom <b>offers</b> you a trade.", "/l/2/trades/2000")
    notify.send([MANAGER], RUNNING, "rules", "The rules change.", "/l/2/rules")
    page = browser.get("/inbox")
    assert "2 unread" in page.text and "<b>offers" not in page.text and "The Rift Regulars" in page.text
    number = messages.latest(MANAGER, 1)[0]["id"]
    answer = browser.get(f"/inbox/{number}")
    assert answer.location == "/l/2/rules" and users.unread_count(MANAGER) == 1
    assert browser.get(answer.location).status_code == 200
    first_read = messages.one_of(MANAGER, number)["read_at"]
    browser.get(f"/inbox/{number}")
    assert messages.one_of(MANAGER, number)["read_at"] == first_read
    browser.post("/inbox/read", data={"newest": number})
    assert users.unread_count(MANAGER) == 0


def test_mark_all_leaves_what_came_in_since(browser):
    clear_inboxes()
    notify.send([MANAGER], RUNNING, "trade", "Seen", "/l/2/")
    newest = messages.latest(MANAGER, 1)[0]["id"]
    notify.send([MANAGER], RUNNING, "trade", "Not seen yet", "/l/2/")
    sign_in(browser, MANAGER)
    browser.post("/inbox/read", data={"newest": newest})
    assert users.unread_count(MANAGER) == 1


def test_nobody_opens_the_messages_of_others(browser):
    clear_inboxes()
    notify.send([MANAGER], RUNNING, "trade", "Private", "/l/2/")
    number = messages.latest(MANAGER, 1)[0]["id"]
    for other in (COMMISSIONER, STRANGER, SITE_ADMIN):
        sign_in(browser, other)
        assert browser.get(f"/inbox/{number}").status_code == 404
        assert "Private" not in browser.get("/inbox").text
        browser.post("/inbox/read", data={"newest": number})
    assert users.unread_count(MANAGER) == 1
    sign_out(browser)
    assert "/login" in browser.get("/inbox").location


def test_a_message_never_leads_to_another_site(browser):
    sign_in(browser, MANAGER)
    for link in ("//evil.example", "https://evil.example", "/\\evil.example", None):
        messages.add(MANAGER, None, "", "x", link, None, FRIDAY)
        assert browser.get(f"/inbox/{messages.latest(MANAGER, 1)[0]['id']}").location == "/inbox"


def test_a_message_of_a_league_you_have_left(browser):
    notify.send([MANAGER], RUNNING, "trade", "Old", "/l/2/")
    db.query("DELETE FROM league_members WHERE league_id = 2 AND user_id = ?", (MANAGER,))
    sign_in(browser, MANAGER)
    answer = browser.get(f"/inbox/{messages.latest(MANAGER, 1)[0]['id']}")
    assert answer.location == "/inbox" and "You aren't in that league any more" in text_of(browser.get("/inbox"))


def test_older_messages_are_on_the_next_page(browser):
    clear_inboxes()
    for number in range(45):
        messages.add(MANAGER, RUNNING, "trade", f"Message number {number}.", "/l/2/", None, FRIDAY)
    sign_in(browser, MANAGER)
    page = browser.get("/inbox").text
    assert "number 44." in page and "number 4." not in page
    older = browser.get(re.search(r'href="(/inbox\?before=\d+)"', page)[1]).text
    assert "number 4." in older and "number 44." not in older and "?before=" not in older


# ── What people hear about ───────────────────────────────────────────────────

def test_week_results_go_to_both_managers_once(season, set_clock):
    clear_inboxes()
    set_clock(2027, 5, 20, 12)                                                       # week 6 is over
    db.query("UPDATE pro_series SET state = 'cancelled' WHERE state <> 'finished'")
    db.query("DELETE FROM scores_due  -- all leagues")
    for _ in range(3):
        weeks.close_due(RUNNING, "2027-05-20T12:00:00Z")
    matchup = db.one("SELECT * FROM matchups WHERE league_id = 2 AND week_no = 6 AND (home_team_id = 201 OR away_team_id = 201)")
    assert matchup["is_final"]
    [(kind, text, link)] = inbox_of(MANAGER)
    assert kind == "week" and link == f"/l/2/week/6/{matchup['id']}"
    won = matchup["winner_team_id"] == 201
    assert text.startswith("Final result, Week 6. " + ("You won against" if won else "You lost against"))
    mine, theirs = (matchup["home_points"], matchup["away_points"]) if matchup["home_team_id"] == 201 else (matchup["away_points"], matchup["home_points"])
    assert text.endswith(f"{mine:.1f} to {theirs:.1f}.")
    assert inbox_of(WATCHER) == []                                                   # they have no team


def test_a_draw(season):
    clear_inboxes()
    db.query("UPDATE matchups SET winner_team_id = NULL WHERE league_id = 2 AND week_no = 1")
    matchups.tell_results(RUNNING, 1)
    assert "You drew against" in inbox_of(MANAGER)[0][1]


def test_the_draft_date_is_in_everybodys_own_time(summer, browser, set_clock):  # noqa: F811
    set_clock(2027, 5, 14, 17)
    league_id = make()
    fill_up(league_id, 2)
    clear_inboxes()
    db.query("UPDATE users SET time_zone = 'Asia/Seoul' WHERE id = 4")
    sign_in(browser, COMMISSIONER)
    browser.post(f"/l/{league_id}/manage/date", data={"draft_day": "2027-07-10", "draft_time": "19:00"})
    assert inbox_of(3) == [("draft", "The draft is on Sat 10 Jul, 19:00.", f"/l/{league_id}/draft")]
    assert inbox_of(4)[0][1] == "The draft is on Sun 11 Jul, 03:00."
    assert inbox_of(COMMISSIONER) == []                                              # they have just typed it in


def test_the_draft_tells_those_who_are_away(summer, set_clock):  # noqa: F811
    set_clock(2027, 7, 10, 12)
    league_id = make()
    fill_up(league_id, 3)
    draft_id = draft.open_lobby(league_id)
    draft.set_order(league_id, draft_id, [row["id"] for row in users.teams_in(league_id)])
    clear_inboxes()
    here = users.membership(league_id, 2)["fantasy_team_id"]
    draft.seen(league_id, draft_id, here)
    draft.kick_off(league_id, draft_id, {})
    assert inbox_of(2) == []                                                         # in the room, and it is their turn
    assert [row[1] for row in inbox_of(3)] == ["The draft has started."]
    board = draft.Board(league_id, draft.get_draft(league_id, draft_id))
    draft.pick(league_id, draft_id, 1, here, board.best_who_fit(here, 1)[0], "a-token-for-1")
    assert [row[1] for row in inbox_of(3)] == ["It's your turn in the draft.", "The draft has started."]
    draft.pause(league_id, draft_id)
    draft.undo_to(league_id, draft_id, 1)
    draft.resume(league_id, draft_id)
    board = draft.Board(league_id, draft.get_draft(league_id, draft_id))
    draft.pick(league_id, draft_id, 1, here, board.best_who_fit(here, 1)[0], "a-token-for-2")
    assert len(inbox_of(3)) == 2                                                     # not again for the same turn


def test_a_practice_draft_tells_nobody(summer, set_clock):  # noqa: F811
    from services import draft_mock
    set_clock(2027, 7, 10, 12)
    league_id = make()
    fill_up(league_id, 3)
    clear_inboxes()
    draft_mock.start_alone(league_id, users.teams_in(league_id)[0]["id"], 2, {})
    assert db.one("SELECT COUNT(*) FROM notifications  -- all leagues")[0] == 0


def test_the_next_season_is_announced_once(browser):
    clear_inboxes()
    db.query("""INSERT INTO competitions (id, code, year, split, name, region, time_zone, starts_on, ends_on)
                VALUES (9, 'LEC', 2027, 'Autumn', 'LEC Autumn 2027', 'Europe', 'Europe/Berlin', '2027-09-01', '2027-11-01')""")
    db.query("UPDATE leagues SET previous_league_id = NULL WHERE id = 2")
    sign_in(browser, COMMISSIONER)
    for _ in range(2):
        answer = browser.post("/l/1/manage/next", data={"competition_id": "9"})
        assert answer.status_code == 302
    assert [row[1] for row in inbox_of(MANAGER)] == ["The next season is ready, and you're in it."]


# ── A manager's own team ─────────────────────────────────────────────────────

def test_a_manager_renames_their_team_and_takes_a_free_colour(browser):
    db.query("DELETE FROM league_members WHERE league_id = 2 AND fantasy_team_id = 207")
    db.query("UPDATE fantasy_teams SET colour = 'blue' WHERE league_id = 2 AND id = 207")     # slate is free now
    sign_in(browser, MANAGER)
    page = browser.get("/l/2/your-team")
    assert re.findall(r'name="colour" value="(\w+)"', page.text) == ["clay", "slate"]
    answer = browser.post("/l/2/your-team", data={"team_name": "  New   Name ", "colour": "slate"})
    assert answer.status_code == 302
    page = browser.get("/l/2/your-team").text
    assert "New Name" in page and '<body class="kit-slate' in page
    assert "New Name" in browser.get("/l/2/table").text
    assert "kit-slate" in browser.get("/leagues").text                                # there too, where the league is not open


@pytest.mark.parametrize("name, colour, sentence", [
    ("Gank Me Later", "clay", "can't have the same name"), ("", "clay", "needs 1 to 30"), ("x" * 31, "clay", "needs 1 to 30"),
    ("Fine", "blue", "Another team wears that colour"), ("Fine", "pink", "Another team wears that colour")])
def test_what_a_team_cannot_be_called(browser, name, colour, sentence):
    sign_in(browser, MANAGER)
    before = [tuple(row) for row in users.teams_in(RUNNING)]
    answer = browser.post("/l/2/your-team", data={"team_name": name, "colour": colour})
    assert answer.status_code == 400 and sentence in text_of(answer)
    assert [tuple(row) for row in users.teams_in(RUNNING)] == before


def test_who_can_change_a_team(browser):
    form = {"team_name": "Mine now", "colour": "clay"}
    for user_id, status in ((WATCHER, 403), (STRANGER, 404), (SITE_ADMIN, 404)):
        sign_in(browser, user_id)
        assert browser.get("/l/2/your-team").status_code == browser.post("/l/2/your-team", data=form).status_code == status
    sign_in(browser, MANAGER)
    assert "stay as they are" in text_of(browser.get(f"/l/{FINISHED}/your-team"))
    assert browser.post(f"/l/{FINISHED}/your-team", data=form).status_code == 409


def test_the_account_page_leads_to_the_team(browser):
    sign_in(browser, MANAGER)
    assert 'href="/l/2/your-team"' in browser.get("/me").text and "/l/1/your-team" not in browser.get("/me").text
    sign_in(browser, WATCHER)
    assert "Your teams" not in browser.get("/me").text


def test_two_teams_never_wear_the_same(summer):  # noqa: F811
    """Whatever people choose, whoever leaves and whoever joins."""
    league_id = make(teams=8)
    fill_up(league_id, 3)
    teams = users.teams_in(league_id)
    league_people.save_own_team(league_id, teams[1]["id"], "Greedy", helpers.COLOURS[4])      # the colour of the 5th place
    league_people.delete_team(league_id, teams[2]["id"])
    for number in range(5):
        league_people.add_team(league_id, f"Late {number}")
    teams = users.teams_in(league_id)
    colours = [kit[0] for kit in helpers.kits_of(teams).values()]
    assert len(colours) == 8 and set(colours) == set(helpers.COLOURS)
    assert helpers.free_colours(teams, teams[0]["id"]) == [colours[0]]


def test_the_crest_goes_along_into_the_next_season(season):
    db.query("""INSERT INTO competitions (id, code, year, split, name, region, time_zone, starts_on, ends_on)
                VALUES (9, 'LEC', 2027, 'Autumn', 'LEC Autumn 2027', 'Europe', 'Europe/Berlin', '2027-09-01', '2027-11-01')""")
    db.query("UPDATE leagues SET previous_league_id = NULL WHERE id = 2")
    old = users.teams_in(FINISHED)
    leagues.reopen(FINISHED, SITE_ADMIN, FRIDAY)
    db.query("UPDATE fantasy_teams SET colour = 'slate' WHERE league_id = 1 AND id = ?", (old[0]["id"],))
    db.query("UPDATE fantasy_teams SET colour = 'blue' WHERE league_id = 1 AND id = ?", (old[7]["id"],))
    leagues.close(FINISHED, COMMISSIONER, None, FRIDAY)
    new_id = leagues.next_season(FINISHED, COMMISSIONER, 9, None, FRIDAY)
    kits = lambda league_id: list(helpers.kits_of(users.teams_in(league_id)).values())          # noqa: E731
    assert kits(new_id) == kits(FINISHED) and kits(new_id)[0][0] == "slate"


# ── A commissioner gives away somebody who is on waivers ─────────────────────

def test_a_player_who_is_given_to_a_team_leaves_the_waivers(season_tuesday):
    from database import moves as stored
    clear_inboxes()
    waiver = stored.open_waivers(RUNNING)[0]
    item = stored.item_in(waiver)
    claims = [move for move in stored.open_moves(RUNNING, "waiting") if move["waiver_id"] == waiver["id"]]
    claimed_by = [move["fantasy_team_id"] for move in claims]
    gets = next(team for team in range(200, 208) if team not in claimed_by)
    role = stored.role_in_pool(RUNNING, item)
    goes = next(stored.item_in(row) for row in stored.roster(RUNNING, gets) if row["role"] == role)
    slots = rules.for_day(RUNNING, "2027-05-11")["season"]["roster"]
    rosters.correct(RUNNING, slots, {gets: ([goes], [item])}, COMMISSIONER, "A mistake", NOW["tuesday"])

    assert stored.open_waiver(RUNNING, item) is None
    for move in claims:
        now_it_is = db.one("SELECT * FROM roster_moves WHERE league_id = 2 AND id = ?", (move["id"],))
        assert now_it_is["status"] == "failed" and "gave" in now_it_is["reason"]
        assert inbox_of(move["fantasy_team_id"] - 198)[0][0] == "move"
    before = [tuple(row) for row in stored.roster(RUNNING, gets)]
    moves.run_claims(RUNNING, "2027-05-11T20:30:00Z")
    assert [tuple(row) for row in stored.roster(RUNNING, gets)] == before
