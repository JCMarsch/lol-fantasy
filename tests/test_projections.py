import math
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.legacy_projections import (  # noqa: E402
    MatchupProjection,
    SeriesState,
    TeamForm,
    blended_ppg,
    expected_games_remaining,
    project_matchup,
    team_win_probability,
)


class TestExpectedGamesRemaining:
    """BO3 state table is exact; other formats fall back to an upper bound."""

    @pytest.mark.parametrize("p, expected", [
        (0.5, 2.5),   # coin flip: max expected length
        (1.0, 2.0),   # A wins every game → 2-0 sweep
        (0.0, 2.0),   # B wins every game → 2-0 sweep
        (0.6, 2.48),  # slight favourite → 2 + 2*0.6*0.4
    ])
    def test_bo3_from_fresh(self, p, expected):
        assert math.isclose(
            expected_games_remaining(3, 0, 0, p), expected, abs_tol=0.01
        )

    def test_bo3_a_leads_one_zero(self):
        assert math.isclose(
            expected_games_remaining(3, 1, 0, 0.6), 1.4, abs_tol=0.001
        )

    def test_bo3_b_leads_zero_one(self):
        assert math.isclose(
            expected_games_remaining(3, 0, 1, 0.6), 1.6, abs_tol=0.001
        )

    def test_bo3_tied_forces_game_three(self):
        assert expected_games_remaining(3, 1, 1, 0.5) == 1.0
        assert expected_games_remaining(3, 1, 1, 0.9) == 1.0

    @pytest.mark.parametrize("wins_a, wins_b", [(2, 0), (2, 1), (0, 2), (1, 2)])
    def test_bo3_series_over(self, wins_a, wins_b):
        assert expected_games_remaining(3, wins_a, wins_b, 0.5) == 0.0

    def test_bo5_fallback_uses_upper_bound(self):
        assert expected_games_remaining(5, 0, 0, 0.5) == 5.0
        assert expected_games_remaining(5, 2, 1, 0.5) == 2.0

    def test_bo5_completed(self):
        assert expected_games_remaining(5, 3, 0, 0.5) == 0.0


class TestBlendedPPG:
    def test_coin_flip_is_midpoint(self):
        assert blended_ppg(0.5, 20.0, 10.0) == 15.0

    def test_certain_win_uses_win_average(self):
        assert blended_ppg(1.0, 20.0, 10.0) == 20.0

    def test_certain_loss_uses_loss_average(self):
        assert blended_ppg(0.0, 20.0, 10.0) == 10.0

    def test_favourite_tilts_toward_wins(self):
        assert blended_ppg(0.7, 20.0, 10.0) == 17.0


class TestTeamWinProbability:
    def test_proportional_to_win_rates(self):
        # wr_a = 0.7, wr_b = 0.3 → p = 0.7 / (0.7 + 0.3) = 0.7
        assert team_win_probability(7, 10, 3, 10) == pytest.approx(0.7)

    def test_winless_team(self):
        # wr_a = 0, wr_b = 1 → denom=1, p=0
        assert team_win_probability(0, 10, 10, 10) == 0.0

    def test_below_min_matches_returns_neutral(self):
        assert team_win_probability(2, 2, 0, 2) == 0.5
        assert team_win_probability(7, 10, 0, 2) == 0.5

    def test_both_winless_returns_neutral(self):
        # denom == 0, guard kicks in
        assert team_win_probability(0, 5, 0, 5) == 0.5

    def test_custom_min_matches(self):
        assert team_win_probability(2, 2, 0, 2, min_matches=2) == 1.0


class TestProjectMatchup:
    """End-to-end on hand-built fixtures. Replaces integration tests."""

    def _rows(self, *pairs):
        return [{"player_name": n, "pro_team": t} for n, t in pairs]

    def test_no_series_returns_zero_totals(self):
        result = project_matchup(
            home_rows=self._rows(("Faker", "T1")),
            away_rows=self._rows(("Chovy", "GEN")),
            series_states=[],
            team_form={
                "Faker": TeamForm(25.0, 10.0),
                "Chovy": TeamForm(22.0, 9.0),
            },
            team_records={"T1": (8, 10), "GEN": (7, 10)},
        )
        assert result.home_total == 0.0
        assert result.away_total == 0.0
        assert result.per_player_points == {}

    def test_coin_flip_matchup_blends_evenly(self):
        # 50/50 series, 2.5 expected games, PPG blend = (20+10)/2 = 15
        # Expected points = 2.5 * 15 = 37.5
        result = project_matchup(
            home_rows=self._rows(("Faker", "T1")),
            away_rows=self._rows(("Chovy", "GEN")),
            series_states=[SeriesState("T1", "GEN", 0, 0, 3)],
            team_form={
                "Faker": TeamForm(20.0, 10.0),
                "Chovy": TeamForm(20.0, 10.0),
            },
            team_records={"T1": (5, 10), "GEN": (5, 10)},
        )
        assert result.home_total == 37.5
        assert result.away_total == 37.5
        assert result.per_team_expected_games["T1"] == pytest.approx(2.5)

    def test_favourite_side_gets_more_points(self):
        # T1 at 80% win rate vs GEN at 20% → p=0.8, E[games]=2.32
        # Faker E[pts] = 2.32 * (0.8*20 + 0.2*10) = 2.32 * 18 = 41.76
        # Chovy E[pts] = 2.32 * (0.2*20 + 0.8*10) = 2.32 * 12 = 27.84
        result = project_matchup(
            home_rows=self._rows(("Faker", "T1")),
            away_rows=self._rows(("Chovy", "GEN")),
            series_states=[SeriesState("T1", "GEN", 0, 0, 3)],
            team_form={
                "Faker": TeamForm(20.0, 10.0),
                "Chovy": TeamForm(20.0, 10.0),
            },
            team_records={"T1": (8, 10), "GEN": (2, 10)},
        )
        assert result.home_total > result.away_total
        assert result.home_total == pytest.approx(41.8, abs=0.1)
        assert result.away_total == pytest.approx(27.8, abs=0.1)

    def test_rejects_players_without_form(self):
        result = project_matchup(
            home_rows=self._rows(("Unknown", "T1")),
            away_rows=self._rows(("Chovy", "GEN")),
            series_states=[SeriesState("T1", "GEN", 0, 0, 3)],
            team_form={"Chovy": TeamForm(20.0, 10.0)},
            team_records={"T1": (5, 10), "GEN": (5, 10)},
        )
        assert result.home_total == 0.0
        assert "Unknown" not in result.per_player_points
        assert "Chovy" in result.per_player_points

    def test_team_playing_two_series_accumulates(self):
        # T1 plays two series this week: vs GEN and vs DK
        result = project_matchup(
            home_rows=self._rows(("Faker", "T1")),
            away_rows=[],
            series_states=[
                SeriesState("T1", "GEN", 0, 0, 3),
                SeriesState("T1", "DK", 0, 0, 3),
            ],
            team_form={"Faker": TeamForm(20.0, 10.0)},
            team_records={
                "T1": (5, 10), "GEN": (5, 10), "DK": (5, 10),
            },
        )
        # Two 50/50 series → 2.5 + 2.5 = 5.0 expected games
        assert result.per_team_expected_games["T1"] == pytest.approx(5.0)
        # Faker: 5 games × 15 PPG = 75
        assert result.home_total == 75.0

    def test_in_progress_series_uses_current_state(self):
        # T1 leads 1-0 in a 50/50 series → 1.5 more games expected
        result = project_matchup(
            home_rows=self._rows(("Faker", "T1")),
            away_rows=[],
            series_states=[SeriesState("T1", "GEN", 1, 0, 3)],
            team_form={"Faker": TeamForm(20.0, 10.0)},
            team_records={"T1": (5, 10), "GEN": (5, 10)},
        )
        # E[games] = 1 + (1-0.5) = 1.5, blended PPG = 15 → 22.5
        assert result.home_total == pytest.approx(22.5, abs=0.01)

    def test_completed_series_contributes_nothing(self):
        result = project_matchup(
            home_rows=self._rows(("Faker", "T1")),
            away_rows=[],
            series_states=[SeriesState("T1", "GEN", 2, 1, 3)],
            team_form={"Faker": TeamForm(20.0, 10.0)},
            team_records={"T1": (5, 10), "GEN": (5, 10)},
        )
        assert result.home_total == 0.0
        assert "T1" not in result.per_team_expected_games

    def test_per_player_ppg_for_player_with_no_upcoming_series(self):
        # Player's team isn't playing — Est PPG should fall back to midpoint
        result = project_matchup(
            home_rows=self._rows(("Faker", "T1"), ("Zeus", "T1")),
            away_rows=self._rows(("BenchGuy", "BRO")),  # BRO not in any series
            series_states=[SeriesState("T1", "GEN", 0, 0, 3)],
            team_form={
                "Faker": TeamForm(20.0, 10.0),
                "Zeus": TeamForm(18.0, 8.0),
                "BenchGuy": TeamForm(16.0, 6.0),
            },
            team_records={"T1": (5, 10), "GEN": (5, 10)},
        )
        # BRO has no series → midpoint fallback = (16+6)/2 = 11
        assert result.per_player_ppg["BenchGuy"] == pytest.approx(11.0)
        assert "BenchGuy" not in result.per_player_points

    def test_returns_matchup_projection_type(self):
        result = project_matchup(
            home_rows=[], away_rows=[], series_states=[],
            team_form={}, team_records={},
        )
        assert isinstance(result, MatchupProjection)
