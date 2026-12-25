"""Skips this folder where there is no Playwright, and gives each test a website and browsers of its own."""

import pytest

from tests import draft_helpers as h
from tests.browser.browsers import Browsers, Room, Website, playwright_path


@pytest.fixture(scope="session")
def browsers():
    where = playwright_path()
    if not where:
        pytest.skip("Playwright is not on this computer")
    started = Browsers(where)
    if not started.ready:
        started.stop()
        pytest.skip("Playwright is here, but its browser does not start")
    yield started
    started.stop()


@pytest.fixture
def website(tmp_path, monkeypatch, browsers):
    """website(teams=2, pick_seconds=20) builds the league and starts the server. Nobody has opened the room yet."""
    site = Website(tmp_path)

    def make(**options):
        monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "draft.db"))
        h.build(tmp_path / "draft.db", **options)
        site.start()
        return site
    yield make
    browsers.order("close_all")
    site.stop()


@pytest.fixture
def enter(browsers):
    """enter(site, 2, 3) opens the room for users 2 and 3, each in a browser of their own."""
    rooms = []

    def make(site, *users, **options):
        opened = [Room(browsers, site, user_id, **options) for user_id in users]
        rooms.extend(opened)
        return opened[0] if len(opened) == 1 else opened
    make.rooms = rooms
    return make
