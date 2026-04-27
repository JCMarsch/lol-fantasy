"""Unit tests for recap's award computations.

The /recap route test covers end-to-end rendering; here we lock in the
structural contract of each compute_* helper so a future edit doesn't
silently drop a key from the render_template context.
"""


def test_compute_team_awards_structure(seeded_client):
    """Must return every key the template expects, even when awards resolve to None."""
    _, _ = seeded_client
    from services import recap
    out = recap.compute_team_awards()
    for key in ("champ_row", "consistent_team_name", "consistent_stdev",
                "best_trade_team", "best_trade_gain",
                "waiver_king_name", "waiver_king_pts"):
        assert key in out
    # Champion should be set — seeded matchup gave team 1 more points than team 2.
    assert out["champ_row"] is not None
    assert out["champ_row"]["team_name"] == "Blast Zone"


def test_compute_player_awards_structure(seeded_client):
    _, _ = seeded_client
    from services import recap
    out = recap.compute_player_awards()
    for key in ("best_game_player", "best_game_pts", "best_game_date",
                "highest_overall_player", "highest_overall_pts",
                "most_improved_player", "most_improved_delta",
                "consistent_player_name", "consistent_player_sd"):
        assert key in out


def test_compute_fun_stats_structure(seeded_client):
    _, _ = seeded_client
    from services import recap
    out = recap.compute_fun_stats()
    for key in ("closest_matchup", "biggest_blowout", "highest_week", "lowest_week"):
        assert key in out
    # Seeded DB has exactly one completed matchup, so closest == biggest.
    assert out["closest_matchup"] is not None
    assert out["biggest_blowout"] is not None


def test_compute_team_awards_handles_empty_db(in_memory_db):
    """No fantasy scores → champion None, nothing blows up."""
    import sys
    sys.modules.pop("services.recap", None)
    from services import recap
    out = recap.compute_team_awards()
    assert out["champ_row"] is None
    assert out["best_trade_team"] is None
    assert out["waiver_king_name"] is None


def test_compute_fun_stats_handles_empty_db(in_memory_db):
    import sys
    sys.modules.pop("services.recap", None)
    from services import recap
    out = recap.compute_fun_stats()
    assert out["closest_matchup"] is None
    assert out["highest_week"] is None
