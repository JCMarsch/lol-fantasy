"""The website for the browser tests, as gunicorn starts it. Only the projections are made up, so that the tests know them."""

import app as app_module
from services import draft_board, draft_clock, projections
from tests import draft_helpers as h


def make_site():
    best = h.points()
    projections.for_items = lambda league_id, items, day: {item: best[draft_board.key_of(item)] for item in items}
    website = app_module.create_app()                    # with its form protection, unlike the other draft tests
    draft_clock.start()
    return website
