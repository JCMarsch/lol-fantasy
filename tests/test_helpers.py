from datetime import date, datetime, timezone

import pytest

from helpers import (
    _champ_key,
    _sort_roster,
    _week_range,
    is_roster_locked,
)


class TestChampKey:
    def test_empty_returns_empty(self):
        assert _champ_key("") == ""
        assert _champ_key(None) == ""

    def test_plain_name_unchanged(self):
        assert _champ_key("Ahri") == "Ahri"
        assert _champ_key("Zed") == "Zed"

    def test_wukong_maps_to_monkeyking(self):
        assert _champ_key("Wukong") == "MonkeyKing"

    def test_renata_glasc_maps_to_renata(self):
        assert _champ_key("Renata Glasc") == "Renata"
        assert _champ_key("RenataGlasc") == "Renata"

    def test_nunu_willump_maps_to_nunu(self):
        assert _champ_key("Nunu & Willump") == "Nunu"
        assert _champ_key("Nunu&Willump") == "Nunu"

    def test_fiddlesticks_casing(self):
        assert _champ_key("Fiddlesticks") == "FiddleSticks"

    def test_apostrophe_stripped(self):
        assert _champ_key("Kai'Sa") == "KaiSa"
        assert _champ_key("Cho'Gath") == "ChoGath"

    def test_spaces_stripped(self):
        assert _champ_key("Lee Sin") == "LeeSin"
        assert _champ_key("Master Yi") == "MasterYi"

    def test_dots_stripped(self):
        assert _champ_key("Dr. Mundo") == "DrMundo"


class TestSortRoster:
    def test_canonical_order(self):
        rows = [
            {"slot": "Support", "name": "s"},
            {"slot": "Top", "name": "t"},
            {"slot": "Team", "name": "x"},
            {"slot": "Jungle", "name": "j"},
            {"slot": "Flex", "name": "f"},
            {"slot": "ADC", "name": "a"},
            {"slot": "Mid", "name": "m"},
        ]
        sorted_rows = _sort_roster(rows)
        assert [r["slot"] for r in sorted_rows] == [
            "Top", "Jungle", "Mid", "ADC", "Support", "Flex", "Team"
        ]

    def test_unknown_slot_goes_last(self):
        rows = [{"slot": "Weird", "name": "?"}, {"slot": "Top", "name": "t"}]
        assert _sort_roster(rows)[0]["slot"] == "Top"
        assert _sort_roster(rows)[1]["slot"] == "Weird"


class TestWeekRange:
    def test_wednesday_returns_surrounding_mon_sun(self, monkeypatch):
        class FakeDate(date):
            @classmethod
            def today(cls):
                return date(2026, 4, 15)  # Wednesday

        monkeypatch.setattr("helpers.date", FakeDate)
        start, end = _week_range()
        assert start == "2026-04-13"  # Monday
        assert end == "2026-04-19"    # Sunday

    def test_monday_is_start(self, monkeypatch):
        class FakeDate(date):
            @classmethod
            def today(cls):
                return date(2026, 4, 13)

        monkeypatch.setattr("helpers.date", FakeDate)
        start, _ = _week_range()
        assert start == "2026-04-13"

    def test_sunday_is_end(self, monkeypatch):
        class FakeDate(date):
            @classmethod
            def today(cls):
                return date(2026, 4, 19)  # Sunday

        monkeypatch.setattr("helpers.date", FakeDate)
        _, end = _week_range()
        assert end == "2026-04-19"


DEFAULT_SETTINGS = {"lock_day": 1, "lock_hour_utc": 22, "unlock_hour_utc": 22}


def _at(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


class TestIsRosterLocked:
    def test_tuesday_before_lock_hour_unlocked(self):
        assert is_roster_locked(DEFAULT_SETTINGS, _at(2026, 4, 14, 21, 59)) is False

    def test_tuesday_at_lock_hour_locked(self):
        assert is_roster_locked(DEFAULT_SETTINGS, _at(2026, 4, 14, 22, 0)) is True

    def test_wednesday_locked(self):
        assert is_roster_locked(DEFAULT_SETTINGS, _at(2026, 4, 15, 12, 0)) is True

    def test_saturday_locked(self):
        assert is_roster_locked(DEFAULT_SETTINGS, _at(2026, 4, 18, 12, 0)) is True

    def test_sunday_before_unlock_hour_locked(self):
        assert is_roster_locked(DEFAULT_SETTINGS, _at(2026, 4, 19, 21, 59)) is True

    def test_sunday_at_unlock_hour_unlocked(self):
        assert is_roster_locked(DEFAULT_SETTINGS, _at(2026, 4, 19, 22, 0)) is False

    def test_monday_unlocked(self):
        assert is_roster_locked(DEFAULT_SETTINGS, _at(2026, 4, 13, 12, 0)) is False

    def test_tuesday_morning_unlocked(self):
        assert is_roster_locked(DEFAULT_SETTINGS, _at(2026, 4, 14, 9, 0)) is False

    def test_override_lock_day(self):
        settings = {"lock_day": 3, "lock_hour_utc": 22, "unlock_hour_utc": 22}
        # Tuesday should now be unlocked since lock_day is Thursday
        assert is_roster_locked(settings, _at(2026, 4, 14, 23, 0)) is False
        # Thursday at lock_hour is locked
        assert is_roster_locked(settings, _at(2026, 4, 16, 22, 0)) is True
