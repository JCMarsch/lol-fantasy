import pytest

from services import legacy_scoring as scoring


@pytest.fixture(autouse=True)
def reset_weights():
    """Reset module-level weights to defaults after each test so apply_weights tests don't bleed."""
    original_player = scoring.PLAYER_WEIGHTS.copy()
    original_team = scoring.TEAM_WEIGHTS.copy()
    yield
    scoring.PLAYER_WEIGHTS.clear()
    scoring.PLAYER_WEIGHTS.update(original_player)
    scoring.TEAM_WEIGHTS.clear()
    scoring.TEAM_WEIGHTS.update(original_team)


class TestCalcPlayerPoints:
    def test_zero_stats_no_win(self):
        assert scoring.calc_player_points(0, 0, 0, 0, 0) == 0.0

    def test_baseline_formula(self):
        # 5k×3 + 2d×-1 + 10a×1.5 + 250cs → 25cs_per_10 × 0.5 + 2 win_bonus
        # = 15 - 2 + 15 + 12.5 + 2 = 42.5
        assert scoring.calc_player_points(5, 2, 10, 250, 1) == 42.5

    def test_no_win_bonus_when_loss(self):
        assert scoring.calc_player_points(5, 0, 0, 0, 0) == 15.0
        assert scoring.calc_player_points(5, 0, 0, 0, 1) == 17.0

    def test_negative_from_deaths(self):
        assert scoring.calc_player_points(0, 3, 0, 0, 0) == -3.0

    def test_cs_fractional(self):
        # 255 cs → 25.5 per_10 × 0.5 = 12.75
        assert scoring.calc_player_points(0, 0, 0, 255, 0) == 12.75


class TestCalcTeamPoints:
    def test_base_win_barons_dragons(self):
        # 1 win × 5 + 2 barons + 3 dragons = 10
        assert scoring.calc_team_points(1, 2, 3) == 10.0

    def test_clean_sweep_adds_bonus(self):
        # 3 wins × 5 + 0 + 0 + sweep 3 = 18
        assert scoring.calc_team_points(3, 0, 0, clean_sweep=True) == 18.0

    def test_perfect_game_adds_bonus(self):
        assert scoring.calc_team_points(1, 0, 0, perfect_game=True) == 10.0

    def test_both_bonuses(self):
        assert scoring.calc_team_points(3, 1, 1, clean_sweep=True, perfect_game=True) == 25.0


class TestApplyWeights:
    def test_override_player_kill_weight(self):
        scoring.apply_weights({"kill_pts": 5.0})
        assert scoring.PLAYER_WEIGHTS["kill"] == 5.0
        # calc reflects the new weight
        assert scoring.calc_player_points(2, 0, 0, 0, 0) == 10.0

    def test_override_team_win_weight(self):
        scoring.apply_weights({"team_win_pts": 10.0})
        assert scoring.TEAM_WEIGHTS["win_bonus"] == 10.0

    def test_invalid_value_ignored(self):
        original = scoring.PLAYER_WEIGHTS["kill"]
        scoring.apply_weights({"kill_pts": "not-a-number"})
        assert scoring.PLAYER_WEIGHTS["kill"] == original

    def test_unknown_keys_ignored(self):
        scoring.apply_weights({"random_key": 99})
        assert "random_key" not in scoring.PLAYER_WEIGHTS


def _team_row(team, win=1, barons=0, dragons=0, game_id="g1"):
    return {
        "player_name": team, "team_name": team,
        "win": win, "barons": barons, "dragons": dragons,
        "kills": 0, "deaths": 0, "assists": 0, "cs": 0,
        "game_id": game_id,
    }


def _player_row(name, team, kills=0, deaths=0, assists=0, cs=0, win=1, game_id="g1"):
    return {
        "player_name": name, "team_name": team,
        "win": win, "barons": 0, "dragons": 0,
        "kills": kills, "deaths": deaths, "assists": assists, "cs": cs,
        "game_id": f"{game_id}_{name}",
    }


class TestDetectCleanSweeps:
    def test_three_wins_is_sweep(self):
        rows = [_team_row("T1", win=1, game_id=f"g{i}") for i in range(3)]
        assert scoring._detect_clean_sweeps(rows) == {"T1"}

    def test_two_wins_is_not_sweep(self):
        rows = [_team_row("T1", win=1), _team_row("T1", win=1)]
        assert scoring._detect_clean_sweeps(rows) == set()

    def test_three_games_with_loss_is_not_sweep(self):
        rows = [_team_row("T1", win=1), _team_row("T1", win=1), _team_row("T1", win=0)]
        assert scoring._detect_clean_sweeps(rows) == set()

    def test_player_rows_ignored(self):
        rows = [_player_row("Faker", "T1", win=1) for _ in range(3)]
        assert scoring._detect_clean_sweeps(rows) == set()


class TestDetectPerfectGames:
    def test_team_with_zero_deaths_detected(self):
        rows = [_player_row(f"p{i}", "T1", deaths=0, game_id="g1") for i in range(5)]
        assert scoring._detect_perfect_games(rows) == {"T1"}

    def test_team_with_any_death_excluded(self):
        rows = [_player_row(f"p{i}", "T1", deaths=0, game_id="g1") for i in range(4)]
        rows.append(_player_row("p5", "T1", deaths=1, game_id="g1"))
        assert scoring._detect_perfect_games(rows) == set()

    def test_team_rows_ignored_for_deaths(self):
        rows = [_team_row("T1")]
        assert scoring._detect_perfect_games(rows) == set()


class TestBuildLookupDicts:
    def test_team_rows_go_to_by_team(self):
        rows = [_team_row("T1", win=1, barons=2, dragons=3)]
        by_player, by_team = scoring.build_lookup_dicts(rows)
        assert by_player == {}
        assert by_team == {"T1": {"wins": 1, "barons": 2, "dragons": 3}}

    def test_player_rows_go_to_by_player(self):
        rows = [_player_row("Faker", "T1")]
        by_player, by_team = scoring.build_lookup_dicts(rows)
        assert "Faker" in by_player
        assert len(by_player["Faker"]) == 1

    def test_multiple_games_sum_team_stats(self):
        rows = [
            _team_row("T1", win=1, barons=1, dragons=2, game_id="g1"),
            _team_row("T1", win=0, barons=0, dragons=1, game_id="g2"),
        ]
        _, by_team = scoring.build_lookup_dicts(rows)
        assert by_team["T1"] == {"wins": 1, "barons": 1, "dragons": 3}


class TestScoreFantasyTeam:
    def test_scores_player_slot_from_games(self):
        roster = [{"slot": "Mid", "player_name": "Faker", "team_pick": None}]
        by_player = {"Faker": [{"kills": 5, "deaths": 0, "assists": 5, "cs": 200, "win": 1}]}
        by_team = {}
        result = scoring.score_fantasy_team(roster, by_player, by_team)
        assert len(result) == 1
        assert result[0]["slot"] == "Mid"
        # 5×3 + 0 + 5×1.5 + 20×0.5 + 2 = 15 + 7.5 + 10 + 2 = 34.5
        assert result[0]["points"] == 34.5

    def test_scores_team_slot_from_aggregated(self):
        roster = [{"slot": "Team", "player_name": None, "team_pick": "T1"}]
        by_player = {}
        by_team = {"T1": {"wins": 1, "barons": 2, "dragons": 1}}
        result = scoring.score_fantasy_team(roster, by_player, by_team)
        # 1×5 + 2 + 1 = 8
        assert result[0]["points"] == 8.0

    def test_sweep_bonus_applied(self):
        roster = [{"slot": "Team", "player_name": None, "team_pick": "T1"}]
        by_team = {"T1": {"wins": 3, "barons": 0, "dragons": 0}}
        result = scoring.score_fantasy_team(
            roster, {}, by_team, sweep_teams={"T1"}
        )
        # 3×5 + 0 + 0 + 3 (sweep) = 18
        assert result[0]["points"] == 18.0

    def test_empty_slot_scores_zero(self):
        roster = [{"slot": "Top", "player_name": None, "team_pick": None}]
        result = scoring.score_fantasy_team(roster, {}, {})
        assert result[0]["points"] == 0.0

    def test_team_slot_empty_pick_scores_zero(self):
        roster = [{"slot": "Team", "player_name": None, "team_pick": None}]
        result = scoring.score_fantasy_team(roster, {}, {})
        assert result[0]["points"] == 0.0
