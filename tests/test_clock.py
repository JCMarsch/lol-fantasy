"""One UTC clock for the whole app."""

import re
import time
from datetime import timezone
from pathlib import Path

import pytest

import clock
import helpers
from services import legacy_matchups as matchups

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_now_utc_is_aware():
    assert clock.now_utc().tzinfo is timezone.utc


def test_today_utc_follows_now_utc(set_clock):
    set_clock(2027, 6, 20, 23, 59)
    assert str(clock.today_utc()) == "2027-06-20"


@pytest.fixture
def uk_server(monkeypatch):
    """Pretend the server runs on UK time."""
    monkeypatch.setenv("TZ", "Europe/London")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_sunday_night_in_summer_is_still_sunday_on_a_uk_server(uk_server, set_clock):
    # 23:59 UTC on Sunday 20 June 2027 is already Monday 00:59 in London.
    set_clock(2027, 6, 20, 23, 59)
    assert helpers._week_range() == ("2027-06-14", "2027-06-20")
    assert matchups.get_current_week_number() == 24


def test_nothing_else_reads_the_system_clock():
    """If this fails, use clock.now_utc() or clock.today_utc() instead."""
    pattern = re.compile(
        r"date\.today\(|datetime\.now\(|datetime\.today\(|utcnow\(|datetime\('now'|date\('now'"
    )
    app_files = list(PROJECT_ROOT.glob("*.py"))
    for folder in ("blueprints", "database", "integrations", "services"):
        app_files += (PROJECT_ROOT / folder).rglob("*.py")

    offenders = []
    for path in app_files:
        if path.name == "clock.py":
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if pattern.search(line):
                offenders.append(f"{path.relative_to(PROJECT_ROOT)}:{number}: {line.strip()}")
    assert offenders == []
