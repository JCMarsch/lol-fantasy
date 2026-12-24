"""The app's one and only clock. All times are UTC.

date.today() and datetime.now() use the server's own time zone. On a UK server
that is one hour ahead of UTC all summer, so Sunday 23:59 UTC would already
count as Monday and the wrong week would be closed.

Import the module, not the functions, so that tests can replace the time:

    import clock
    clock.today_utc()

In a test, replace only now_utc(), because today_utc() is built on it (or use
the `set_clock` fixture in tests/conftest.py, which does exactly this):

    monkeypatch.setattr(clock, "now_utc", lambda: some_aware_datetime)
"""

from datetime import date, datetime, timezone


def now_utc() -> datetime:
    """The current moment as a datetime that knows it is in UTC."""
    return datetime.now(timezone.utc)


def today_utc() -> date:
    """Today's date in UTC."""
    return now_utc().date()
