"""Real browsers and a real web server for the tests in this folder.

Playwright is used through node, because the website itself needs neither. If node or Playwright is not on
this computer, playwright_path() gives None and the tests are skipped.
"""

import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from tests import draft_helpers as h

PROJECT = Path(__file__).resolve().parents[2]
PATIENCE = 90                                            # seconds, for an order to a browser


def playwright_path():
    """Where node finds Playwright: installed for this project, or for the whole computer. None if it is nowhere."""
    if not shutil.which("node"):
        return None
    find = "try { console.log(require.resolve('playwright')) } catch { }"
    everywhere = Path(shutil.which("node")).resolve().parents[1] / "lib" / "node_modules"
    found = subprocess.run(["node", "-e", find], cwd=PROJECT, capture_output=True, text=True,
                           env={**os.environ, "NODE_PATH": str(everywhere)})
    return found.stdout.strip() or None


# ── The browsers ─────────────────────────────────────────────────────────────

class Browsers:
    """Starts bridge.js and speaks with it. Several threads may ask at the same time."""

    def __init__(self, playwright):
        self.process = subprocess.Popen(["node", str(Path(__file__).with_name("bridge.js")), playwright],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.waiting = {0: queue.Queue()}                # {number of the order: where its answer goes}
        self.number = 0
        self.lock = threading.Lock()
        threading.Thread(target=self._listen, daemon=True).start()
        try:
            self.ready = "value" in self.waiting[0].get(timeout=PATIENCE)
        except queue.Empty:
            self.ready = False

    def _listen(self):
        for line in self.process.stdout:
            answer = json.loads(line)
            self.waiting.pop(answer["id"]).put(answer) if answer["id"] else self.waiting[0].put(answer)
        self.waiting[0].put({"error": "the browsers are gone"})

    def order(self, what, **details):
        mine = queue.Queue()
        with self.lock:
            self.number += 1
            self.waiting[self.number] = mine
            self.process.stdin.write(json.dumps({"id": self.number, "what": what, **details}) + "\n")
            self.process.stdin.flush()
        answer = mine.get(timeout=PATIENCE)
        if "error" in answer:
            raise AssertionError(f"{what} {details}: {answer['error']}")
        return answer.get("value")

    def stop(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


# ── The website ──────────────────────────────────────────────────────────────

class Website:
    """The real app on a real web server, on a database of its own. made_by = the function in server.py that starts it."""

    def __init__(self, folder, made_by="make_site", league_id=1):
        self.folder, self.made_by, self.league_id = folder, made_by, league_id
        with socket.socket() as free:                    # any port that nobody uses
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        self.process = None

    def start(self):
        self.process = subprocess.Popen(
            [sys.executable, "-m", "gunicorn", f"tests.browser.server:{self.made_by}()", "--bind", f"127.0.0.1:{self.port}",
             "--threads", "16", "--log-level", "error"], cwd=PROJECT)
        for _ in range(200):
            with socket.socket() as knock:
                if knock.connect_ex(("127.0.0.1", self.port)) == 0:
                    return
            time.sleep(0.05)
        raise AssertionError("the website did not start")

    def stop(self):
        if self.process:
            self.process.terminate()
            self.process.wait(timeout=20)
            self.process = None

    def address(self, path=""):
        return f"http://127.0.0.1:{self.port}/l/{self.league_id}{path}"


# ── One person with the draft room open ──────────────────────────────────────

class Room:
    """What a person can see and do in the draft room. Everything goes through the page, as with a finger."""

    def __init__(self, browsers, site, user_id, name=None, phone=True, still=True, width=None, height=None,
                 path="/draft"):
        self.browsers, self.site, self.user_id = browsers, site, user_id
        self.name = name or f"user{user_id}"
        self.order("open", address=site.address(path), cookie=h.cookie_for(user_id), touch=phone, still=still,
                   width=width or (390 if phone else 1440), height=height or (844 if phone else 900))

    def order(self, what, **details):
        return self.browsers.order(what, name=self.name, **details)

    # What they see

    def sees(self, where="body"):
        return self.order("text", where=where)

    def suggested(self):
        """The key of the player on the painting, "player:7", and the line above, "Suggested" or "Your choice"."""
        return self.run("document.querySelector('#suggestion .hold')?.dataset.key"), self.sees("#suggestion .lab")

    def seconds(self):
        """The time left as it stands on the screen."""
        words = self.sees("#bar [data-time]")
        minutes, seconds = words.split(":")
        return int(minutes) * 60 + int(seconds)

    def state(self, what):
        """One thing from the server's last answer, as the page keeps it."""
        return self.run(f"window.Draft.state.{what}")

    def wait_for(self, code, seconds=10):
        """Until this JavaScript is true on the page."""
        self.order("wait", code=code, ms=seconds * 1000)

    def wait_to_see(self, words, seconds=10, where="body"):
        try:
            self.wait_for(f"(document.querySelector({json.dumps(where)})?.innerText || '').replace(/\\s+/g, ' ')"
                          f".includes({json.dumps(words)})", seconds)
        except AssertionError:
            raise AssertionError(f"{self.name} does not see {words!r} but: {self.sees(where)[:1500]}") from None

    # What they do

    def tap(self, where):
        self.order("click", where=where)

    def do(self, what, key=None):
        """Taps the button that does this, and if there are several, the one for this player."""
        self.tap(f'[data-do="{what}"]' + (f'[data-key="{key}"]' if key else ""))

    def tab(self, what):
        self.tap(f'[data-tab="{what}"]')

    def select(self, key):
        """Chooses somebody else in the window that Change opens, or in the list if they are not in it."""
        self.do("change")
        if self.run(f"Boolean(document.querySelector('#sheet [data-do=select][data-key=\"{key}\"]'))"):
            self.tap(f'#sheet [data-do="select"][data-key="{key}"]')
        else:
            self.do("browse")
            self.tap(f'#pool [data-do="select"][data-key="{key}"]')

    def run(self, code):
        return self.order("run", code=code)

    def network(self, *rules):
        """rules: {"path": "/choose", "what": "lose the question", "ms": 900, "times": 1}. bridge.js
        says what else can go wrong."""
        self.order("network", rules=list(rules))

    def other_tab(self, name):
        """The same person in another tab of the same browser."""
        tab = Room.__new__(Room)
        tab.browsers, tab.site, tab.user_id, tab.name = self.browsers, self.site, self.user_id, name
        self.browsers.order("another_tab", name=name, address=self.site.address("/draft"), **{"from": self.name})
        return tab
