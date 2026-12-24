from collections import Counter

from services import legacy_matchups as matchups


class TestWeekDateRange:
    def test_first_week_of_2024(self):
        start, end = matchups.week_date_range(1, 2024)
        assert start == "2024-01-01"
        assert end == "2024-01-07"

    def test_mid_year_week(self):
        start, end = matchups.week_date_range(20, 2026)
        # Week 20 of 2026 starts on Monday 2026-05-11
        assert start == "2026-05-11"
        assert end == "2026-05-17"

    def test_year_defaults_to_current(self, monkeypatch):
        # Just ensure no crash when year=None — don't assert on today-dependent value
        start, end = matchups.week_date_range(1)
        assert start < end


class TestRoundRobinPairs:
    def test_six_team_produces_five_rounds(self):
        teams = [1, 2, 3, 4, 5, 6]
        rounds = matchups._round_robin_pairs(teams)
        assert len(rounds) == 5

    def test_each_round_has_three_matchups(self):
        teams = [1, 2, 3, 4, 5, 6]
        rounds = matchups._round_robin_pairs(teams)
        for rnd in rounds:
            assert len(rnd) == 3

    def test_no_self_pairings(self):
        teams = [1, 2, 3, 4, 5, 6]
        rounds = matchups._round_robin_pairs(teams)
        for rnd in rounds:
            for home, away in rnd:
                assert home != away

    def test_each_team_plays_every_other_exactly_once(self):
        teams = [1, 2, 3, 4, 5, 6]
        rounds = matchups._round_robin_pairs(teams)
        # Count how many times each unordered pair appears across all rounds
        pair_counts = Counter(
            frozenset((h, a)) for rnd in rounds for h, a in rnd
        )
        # C(6,2) = 15 unordered pairs, each should appear exactly once
        assert len(pair_counts) == 15
        assert set(pair_counts.values()) == {1}

    def test_every_team_plays_exactly_once_per_round(self):
        teams = [1, 2, 3, 4, 5, 6]
        rounds = matchups._round_robin_pairs(teams)
        for rnd in rounds:
            playing = [team for pair in rnd for team in pair]
            assert sorted(playing) == sorted(teams)
