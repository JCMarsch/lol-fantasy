"""The thread that runs the draft clock, and one test in real time with a real web server."""

import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import time

import pytest

from database import connection as db
from services import draft, draft_board, draft_clock
from tests import draft_helpers as h

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "draft.db"))
    h.build(tmp_path / "draft.db", teams=2, pick_seconds=10)
    return tmp_path


@pytest.fixture
def quick(monkeypatch):
    """The thread ticks every hundredth of a second, and is stopped at the end."""
    monkeypatch.setattr(draft_clock, "EVERY_SECONDS", 0.01)
    yield
    draft_clock.stop()


def wait_until(condition, seconds=5):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "it took too long"
        time.sleep(0.02)


def test_only_one_can_hold_the_clock(site):
    first = draft_clock.take_lock()
    assert first and draft_clock.take_lock() is None
    first.close()
    second = draft_clock.take_lock()
    assert second
    second.close()


def test_another_process_cannot_take_the_clock_until_the_first_one_is_gone(site):
    code = "from services import draft_clock; lock = draft_clock.take_lock(); print(bool(lock), flush=True); input()"
    other = subprocess.Popen([sys.executable, "-c", code], cwd=PROJECT, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert other.stdout.readline().strip() == b"True"
        assert draft_clock.take_lock() is None
    finally:
        other.kill()                                     # no goodbye: the system lets go of the lock
        other.communicate()
    lock = draft_clock.take_lock()
    assert lock
    lock.close()


def test_the_thread_starts_once_and_survives_errors(site, quick, monkeypatch):
    """It also runs with DISABLE_SCHEDULER=1, which is set for all tests."""
    calls = []

    def tick_all():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("the first tick goes wrong")

    monkeypatch.setattr(draft, "tick_all", tick_all)
    draft_clock.start()
    thread = draft_clock._thread
    draft_clock.start()
    assert draft_clock._thread is thread
    wait_until(lambda: len(calls) > 3)


def test_a_second_clock_waits_until_the_first_one_stops(site, quick, monkeypatch):
    calls = []
    monkeypatch.setattr(draft, "tick_all", lambda: calls.append(1))
    other = draft_clock.take_lock()                      # as if another process had it
    draft_clock.start()
    time.sleep(0.2)
    assert calls == []
    other.close()
    wait_until(lambda: calls)


def test_the_health_page_hears_about_a_clock_that_stands_still(site):
    assert draft_clock.problem(h.START) is None
    draft.open_lobby(1)
    draft.kick_off(1, 1, {}, now=h.START)
    assert draft_clock.problem(h.START + 5_000) is None
    assert draft_clock.problem(h.START + 20_000)
    draft.pause(1, 1, now=h.START + 20_000)
    assert draft_clock.problem(h.START + 90_000) is None


@pytest.mark.parametrize("switch, runs", [("", b"True"), ("1", b"False")])
def test_the_website_starts_the_clock_by_itself(site, switch, runs):
    """As gunicorn does it: import app. Switching off the other jobs must not stop the draft clock."""
    code = "import app; from services import draft_clock; print(draft_clock._thread is not None)"
    result = subprocess.run([sys.executable, "-c", code], cwd=PROJECT, capture_output=True, timeout=30,
                            env={**os.environ, "DISABLE_SCHEDULER": "1", "DISABLE_DRAFT_CLOCK": switch})
    assert result.stdout.strip() == runs, result.stderr


# ── In real time ─────────────────────────────────────────────────────────────

class LocalServer(http.client.HTTPConnection):
    """HTTP through a file instead of the network, which is blocked in the tests."""

    def __init__(self, path):
        super().__init__("localhost", timeout=5)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(5)
        self.sock.connect(self.path)


def ask(path, user_id, address, body=None):
    """One request, sent again if the process that had it was killed. The page does the same."""
    for _ in range(20):
        connection = LocalServer(path)
        try:
            connection.request("GET" if body is None else "POST", address, json.dumps(body or {}),
                               {"Cookie": h.cookie_for(user_id), "Accept": "application/json",
                                "Content-Type": "application/json"})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        except (OSError, http.client.HTTPException):
            time.sleep(0.2)
        finally:
            connection.close()
    raise AssertionError("the server does not answer")


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX") or sys.platform == "win32", reason="gunicorn does not run on Windows")
def test_real_time_two_processes_by_mistake_and_the_one_with_the_clock_dies(site):
    """About 14 seconds: a pick of 10 seconds on a real server with --workers 2. After three seconds the
    process that has the clock is killed. The manager is in the room, selects a player and never locks in."""
    ticks, address = site / "ticks.txt", str(site / "web.sock")
    server = subprocess.Popen(
        [sys.executable, "-m", "gunicorn", "tests.draft_helpers:make_site()", "--bind", f"unix:{address}",
         "--workers", "2", "--threads", "4", "--log-level", "error"],
        cwd=PROJECT, env={**os.environ, "TICK_LOG": str(ticks)})

    def who_ticks():
        return ticks.read_text().split() if ticks.exists() else []

    try:
        wait_until(lambda: os.path.exists(address) and who_ticks(), 10)
        status, answer = ask(address, 1, "/l/1/draft/admin/start", {})
        assert status == 200
        deadline = answer["state"]["deadline_ms"]
        wish = h.who_fits(1)[7]
        time.sleep(2)
        assert ask(address, 1, "/l/1/draft/choose", {"turn": 1, "item": wish, "page": "his-page", "tap": 1, "knows": 0})[0] == 200

        before = who_ticks()
        assert len(set(before)) == 1                     # two processes, one clock
        os.kill(int(before[0]), signal.SIGKILL)

        while not db.query("SELECT 1 FROM draft_selections WHERE league_id = 1"):
            assert ask(address, 1, "/l/1/draft/state")[0] == 200
            assert draft.now_ms() < deadline + 10_000, "the clock has stopped"
            time.sleep(0.5)

        after = who_ticks()[len(before):]
        assert len(set(after)) == 1 and after[0] != before[0]
        pick = db.query("SELECT * FROM draft_selections WHERE league_id = 1")
        assert len(pick) == 1 and pick[0]["source"] == "chosen"
        assert draft_board.item_of(pick[0]["player_id"], pick[0]["pro_team_id"]) == wish
        assert deadline + draft.GRACE_MS < pick[0]["made_ms"] < deadline + 5_000
        state = ask(address, 2, "/l/1/draft/state")[1]
        assert state["turn_no"] == 2 and state["deadline_ms"] - pick[0]["made_ms"] == 10_000
    finally:
        server.terminate()
        server.wait(timeout=20)
