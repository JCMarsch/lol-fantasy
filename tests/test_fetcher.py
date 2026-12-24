import pandas as pd
import pytest

from integrations import fetcher


class TestSafeInt:
    def test_int_passthrough(self):
        assert fetcher._safe_int(5) == 5

    def test_zero(self):
        assert fetcher._safe_int(0) == 0

    def test_string_digit(self):
        assert fetcher._safe_int("7") == 7

    def test_negative_returns_default(self):
        assert fetcher._safe_int(-3) == 0
        assert fetcher._safe_int(-3, default=99) == 99

    def test_none_returns_default(self):
        assert fetcher._safe_int(None) == 0
        assert fetcher._safe_int(None, default=1) == 1

    def test_invalid_string_returns_default(self):
        assert fetcher._safe_int("abc") == 0
        assert fetcher._safe_int("1.5") == 0  # int("1.5") raises


class TestParseDate:
    def test_iso_with_time(self):
        assert fetcher._parse_date("2026-03-15 14:22:00") == "2026-03-15"

    def test_plain_iso(self):
        assert fetcher._parse_date("2026-03-15") == "2026-03-15"

    def test_us_format(self):
        assert fetcher._parse_date("3/15/2026") == "2026-03-15"

    def test_nan_returns_today(self, set_clock):
        set_clock(2026, 6, 14, 23, 59)
        assert fetcher._parse_date(float("nan")) == "2026-06-14"

    def test_unparseable_returns_first_10_chars(self):
        assert fetcher._parse_date("not-a-date-really") == "not-a-date"


class TestNorm:
    def test_lowercases(self):
        assert fetcher._norm("T1") == "t1"

    def test_strips_spaces(self):
        assert fetcher._norm("Gen G") == "geng"

    def test_strips_dots_dashes_underscores(self):
        assert fetcher._norm("KT.Rolster") == "ktrolster"
        assert fetcher._norm("Hanwha-Life") == "hanwhalife"
        assert fetcher._norm("Dplus_KIA") == "dpluskia"

    def test_already_normalised(self):
        assert fetcher._norm("t1") == "t1"
