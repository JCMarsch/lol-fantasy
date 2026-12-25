"""The website for the browser tests, as gunicorn starts it. Only the projections are made up, so that the tests know them."""

from datetime import datetime

import app as app_module
import clock
from services import draft_board, draft_clock, projections
from tests import draft_helpers as h


def make_site():
    best = h.points()
    projections.for_items = lambda league_id, items, day: {item: best[draft_board.key_of(item)] for item in items}
    website = app_module.create_app()                    # with its form protection, unlike the other draft tests
    draft_clock.start()
    return website


def make_season():
    """The season of tests/season_2027.py, late on the evening of Sunday 16 May: week 6 is over, rosters are open, and
    the last matches of week 7 are more than six days away."""
    clock.now_utc = lambda: datetime.fromisoformat("2027-05-16T22:30:00+00:00")
    return app_module.create_app()


def make_season_friday():
    """The same season on Friday 14 May, with rosters locked."""
    clock.now_utc = lambda: datetime.fromisoformat("2027-05-14T17:40:00+00:00")
    return app_module.create_app()
