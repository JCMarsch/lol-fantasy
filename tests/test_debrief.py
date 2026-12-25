"""Unit tests for debrief helpers.

The /matchup/<id> route test in test_routes_matchup.py gives end-to-end
coverage. These tests lock in the individual helper contracts so future
edits to one piece don't silently shift the debrief output.
"""

import pytest

from services import debrief


class _Row(dict):
    """Dict that answers `.keys()` via its keys() method (matches sqlite3.Row)."""
    def __getitem__(self, key):
        return super().__getitem__(key)


def _score_row(player_name, slot, pts, pro_team=None):
    return _Row(player_name=player_name, slot=slot, pts=pts, pro_team=pro_team)


def test_enrich_roster_scores_player_with_form():
    rows = [_score_row("Faker", "Mid", 28.0, pro_team="T1")]
    all_form = {"Faker": {"season_avg": 12.5}}
    gtw = {"T1": 2}  # played 2 games this week

    out = debrief._enrich_roster(
        rows, "Blast Zone", all_form, gtw,
        week_game_stats={"Faker": {"kills": 6, "deaths": 1, "assists": 8, "cs": 300, "games": 2}},
        season_stat_avgs={"Faker": {"kills_avg": 4.0}},
        week_team_stats={},
        per_game_players={},
        per_game_teams={},
    )

    assert len(out) == 1
    p = out[0]
    assert p["player_name"] == "Faker"
    assert p["pts"] == 28.0
    # expected = season_avg (12.5) * games (2) = 25.0; delta = pts - expected = +3.0
    assert p["expected"] == 25.0
    assert p["delta"] == 3.0
    assert p["kills"] == 6
    assert p["kills_avg"] == 4.0


def test_enrich_roster_handles_missing_form():
    rows = [_score_row("Rookie", "Top", 0.0, pro_team="T1")]
    out = debrief._enrich_roster(
        rows, "X", all_form={}, gtw={"T1": 1},
        week_game_stats={}, season_stat_avgs={}, week_team_stats={},
        per_game_players={}, per_game_teams={},
    )
    p = out[0]
    assert p["season_avg"] == 0
    assert p["expected"] is None
    assert p["delta"] is None


def test_enrich_roster_team_slot_pulls_team_stats():
    rows = [_score_row("T1", "Team", 18.0)]
    out = debrief._enrich_roster(
        rows, "Blast Zone", all_form={"T1": {"season_avg": 6.0}}, gtw={"T1": 3},
        week_game_stats={}, season_stat_avgs={},
        week_team_stats={"T1": {"wins": 2, "barons": 3, "dragons": 4, "games": 3}},
        per_game_players={}, per_game_teams={"T1": [{"date": "2026-01-07"}]},
    )
    p = out[0]
    assert p["slot"] == "Team"
    assert p["wins"] == 2
    assert p["barons"] == 3
    assert p["dragons"] == 4
    # expected = 6.0 * 3 games = 18.0; delta = 0.0
    assert p["expected"] == 18.0
    assert p["delta"] == 0.0


def test_consistency_score_counts_met_and_total():
    enriched = [
        {"player_name": "A", "delta": 2.0},
        {"player_name": "B", "delta": -1.0},
        {"player_name": "C", "delta": 0.0},
        {"player_name": "D", "delta": None},          # no delta → excluded
        {"player_name": "",  "delta": 10.0},          # empty name → excluded
    ]
    met, total = debrief._consistency_score(enriched)
    assert total == 3    # A, B, C
    assert met == 2      # A and C (>=0)


def test_slot_comparison_orders_canonically():
    home = [
        {"slot": "Top",  "pts": 10.0},
        {"slot": "Mid",  "pts": 5.0},
        {"slot": "Team", "pts": 8.0},
    ]
    away = [
        {"slot": "Top",  "pts": 3.0},
        {"slot": "Mid",  "pts": 9.0},
        {"slot": "Team", "pts": 8.0},
    ]
    out = debrief._slot_comparison(home, away)
    slots = [s["slot"] for s in out]
    assert slots == ["Top", "Mid", "Team"]     # canonical order, no Jungle/ADC/Support/Flex since unseen
    assert out[0]["home_won"] and not out[0]["away_won"]
    assert out[1]["away_won"] and not out[1]["home_won"]
    # Tie — neither side wins.
    assert not out[2]["home_won"] and not out[2]["away_won"]


def test_build_narrative_includes_close_margin_line():
    matchup = {"home_team_name": "A", "away_team_name": "B"}
    winner_top = {"player_name": "MVP", "pts": 20.0, "delta": 5.0}
    lines = debrief._build_narrative(
        matchup, "A", "B", 50.0, 45.0, 50.0, 45.0, margin=5.0,
        winner_top=winner_top, loser_worst=None, overperformer=None,
    )
    joined = " ".join(lines)
    assert "A defeated B" in joined
    assert "close one" in joined    # margin < 15


def test_build_narrative_tie_skips_winner_lines():
    matchup = {"home_team_name": "A", "away_team_name": "B"}
    lines = debrief._build_narrative(
        matchup, None, None, 50.0, 50.0, 50.0, 50.0, margin=0.0,
        winner_top=None, loser_worst=None, overperformer=None,
    )
    joined = " ".join(lines)
    assert "draw" in joined
    assert "defeated" not in joined


def test_build_debrief_returns_none_for_non_completed(in_memory_db):
    # End-to-end on the route already covers completed; here verify the
    # early-return guard for a pending matchup.
    matchup = {
        "status": "pending",
        "home_points": None, "away_points": None,
        "winner_team_id": None,
        "home_team_id": 1, "away_team_id": 2,
        "home_team_name": "A", "away_team_name": "B",
    }
    assert debrief.build_debrief(matchup, [], [], {}, week_num=1) is None


def test_build_debrief_of_a_finished_matchup(old_seeded_db):
    """The page that showed this is gone; the builder is checked on the same matchup here."""
    db = old_seeded_db
    row = db.get_db().execute(
        """SELECT m.*, h.team_name AS home_team_name, a.team_name AS away_team_name
           FROM matchups m JOIN fantasy_teams h ON h.id = m.home_team_id
                           JOIN fantasy_teams a ON a.id = m.away_team_id WHERE m.id = 1""").fetchone()
    out = debrief.build_debrief(dict(row), [], [], {}, week_num=1)
    text = " ".join(str(value) for value in out.values())
    assert "Blast Zone" in text and "Dragon Soul" in text
