"""What tests/test_rehearsal_jobs.py needs on top of tests/rehearsal.py: a site that starts empty, a server that is
started, cut off and started again, a pretend Leaguepedia, and a list of the messages that everybody should have.

Here nothing is written into the database and no step is called by hand. People click, the invented season
(tests/pro_season.py) goes on, and what the server's timer would call every minute is called as time goes by.
"""

import html
import re
import threading

import requests

import app as app_module
import scheduler
from blueprints import auth
from database import site
from integrations import leaguepedia
from scripts import create_admin
from services import jobs
from tests.rehearsal import PASSWORD, SITE, Book, Person, World
from tests.test_pro_data import Answer


class Timer:
    """Stands in for APScheduler, because a season can't be played in real minutes. It only remembers what to call."""

    def __init__(self, **options):
        self.work = []

    def add_job(self, function, **options):
        self.work.append(function)

    def start(self):
        pass


class Wiki:
    """Leaguepedia, as it is at this moment of the season."""

    def __init__(self, world, season):
        self.world, self.season, self.is_down, self.asked = world, season, False, 0

    def get(self, url, params=None, headers=None, timeout=None):
        self.asked += 1
        if self.is_down:
            raise requests.ConnectionError("no answer")
        rows = self.season.wiki(self.world.now)[params["tables"]]
        page = rows[params["offset"]:params["offset"] + params["limit"]]
        return Answer({"cargoquery": [{"title": row} for row in page]})


class Site(World):
    """The website and its server. boss is the person who set it up, and so the site admin."""

    def __init__(self, path, monkeypatch, season, boss, seed):
        self.people, self.expected, self.quiet = [], {}, set()
        monkeypatch.setattr(scheduler, "BackgroundScheduler", Timer)
        monkeypatch.setattr(scheduler, "_scheduler", None)
        monkeypatch.setattr(jobs, "switched_on_at", None)
        monkeypatch.setenv("DISABLE_SCHEDULER", "0")
        self.open_the_site(path, monkeypatch, seed)
        self.season, self.wiki = season, Wiki(self, season)
        monkeypatch.setattr(leaguepedia.requests, "get", self.wiki.get)
        monkeypatch.setattr(leaguepedia.time, "sleep", lambda seconds: None)
        self.start_server()
        create_admin.make_admin(boss, PASSWORD)
        self.boss = self.person(boss)

    def person(self, name):
        self.people.append(Person(self, name))
        self.expected[name] = []
        return self.people[-1]

    # ── The server ───────────────────────────────────────────────────────────

    def start_server(self):
        """As the web process does it. What was only in memory is gone. The browsers still have their cookies."""
        auth.forget_failures()
        scheduler._scheduler, self.app = None, app_module.create_app()
        app_module.start_background_work()
        for person in self.people:
            person.browser.application = self.app

    def play_what_is_due(self):
        """The season goes on by itself: the wiki looks at the clock."""

    def jobs(self):
        """What the timer does. Only the wiki may fail, and only when it is down."""
        for work in scheduler._scheduler.work:
            work()
        for job in ("league_work", "backup", *([] if self.wiki.is_down else ["results", "schedule"])):
            last = site.last_run(job)
            assert last is None or last["status"] == "ok" or last["started_at"] < self.now, (job, last["detail"])

    def is_healthy(self):
        answer = self.app.test_client().get("/healthz", base_url=SITE)
        assert answer.status_code == (200 if answer.get_json()["ok"] else 503)
        return answer.get_json()["ok"]

    @staticmethod
    def wait_for_the_button():
        """A job that was started from a page runs in a thread of its own."""
        for thread in threading.enumerate():
            if thread.name.startswith("job-"):
                thread.join(60)

    # ── The inboxes ──────────────────────────────────────────────────────────

    def expect(self, people, text, kind=None):
        """kind = one that people can switch off."""
        for person in people:
            if kind is None or (person.name, kind) not in self.quiet:
                self.expected[person.name].append(text)


def inbox(person):
    """[(address, text)] of all their messages, page after page, the newest first."""
    found, address = [], "/inbox"
    while address:
        page = person.open(address).page
        found += [(link, " ".join(html.unescape(text).split()))
                  for link, text in re.findall(r'href="(/inbox/\d+)".*?<b>(.*?)</b>', page, flags=re.S)]
        older = re.search(r'href="(/inbox\?before=\d+)"', page)
        address = older and older[1]
    return found


def same_messages(found, expected):
    """The same texts, each as often as it should be. Points may differ by a tenth, from rounding."""
    number = r"\d+\.\d\b"

    def in_order(texts):
        return sorted(texts, key=lambda text: re.sub(number, "#", text))
    found, expected = in_order(found), in_order(expected)
    if [re.sub(number, "#", text) for text in found] != [re.sub(number, "#", text) for text in expected]:
        return False
    return all(abs(float(a) - float(b)) < 0.11 for one, other in zip(found, expected)
               for a, b in zip(re.findall(number, one), re.findall(number, other)))


class OurBook(Book):
    """The bookkeeping of tests/rehearsal.py, but the points come from the invented season and not from the database."""

    def __init__(self, world, competition_id, names):
        """names = {item: what the season calls them}"""
        super().__init__(world)
        self.competition, self.names = competition_id, names

    def points_of(self, item, day):
        return self.world.season.points(self.names[item], day)

    def has_begun(self, day):
        return self.world.season.has_begun(day, self.world.now)

    def played_days(self):
        return self.world.season.days_until(self.world.now)
