import pytest

from services import legacy_trades as trades


@pytest.fixture
def mock_db(monkeypatch):
    """Replaces the two db calls inside _check_roster_after_trade with in-memory dicts."""
    state = {
        "player_slots": {
            "Top": 1, "Jungle": 2, "Mid": 3, "ADC": 4, "Support": 5, "Flex": None,
        },
        "team_slot": "T1",
    }

    def get_roster_player_slots(team_id):
        return dict(state["player_slots"])

    def get_roster_team_slot(team_id):
        return state["team_slot"]

    monkeypatch.setattr(trades.db, "get_roster_player_slots", get_roster_player_slots)
    monkeypatch.setattr(trades.db, "get_roster_team_slot", get_roster_team_slot)
    return state


def _leaving_player(player_id):
    return {"player_id": player_id, "team_pick": None}


def _arriving_player(player_id, role, name="NewPlayer"):
    return {"player_id": player_id, "role": role, "display_name": name, "team_pick": None}


def _arriving_team(team):
    return {"player_id": None, "role": None, "display_name": team, "team_pick": team}


def _leaving_team(team):
    return {"player_id": None, "team_pick": team}


class TestCheckRosterAfterTrade:
    def test_simple_swap_succeeds(self, mock_db):
        # Drop Mid player #3, receive a new Mid player
        ok, err = trades._check_roster_after_trade(
            team_id=1,
            leaving_players=[_leaving_player(3)],
            arriving_players=[_arriving_player(99, "Mid")],
        )
        assert ok is True
        assert err is None

    def test_arriving_player_goes_to_flex_when_role_slot_occupied(self, mock_db):
        # Don't drop anyone, but receive a new Mid — should land in empty Flex
        ok, err = trades._check_roster_after_trade(
            team_id=1,
            leaving_players=[],
            arriving_players=[_arriving_player(99, "Mid")],
        )
        assert ok is True
        assert err is None

    def test_overfull_roster_fails(self, mock_db):
        # Flex is empty; fill it first, then try to add another Mid
        mock_db["player_slots"]["Flex"] = 999
        ok, err = trades._check_roster_after_trade(
            team_id=1,
            leaving_players=[],
            arriving_players=[_arriving_player(99, "Mid", "Chovy")],
        )
        assert ok is False
        assert "Chovy" in err
        assert "Flex" in err

    def test_team_pick_occupies_team_slot(self, mock_db):
        # Dropping no team, receiving a team — fails because Team slot is occupied
        ok, err = trades._check_roster_after_trade(
            team_id=1,
            leaving_players=[],
            arriving_players=[_arriving_team("T2")],
        )
        assert ok is False
        assert "T1" not in err  # error names the incoming team
        assert "T2" in err

    def test_team_swap_succeeds(self, mock_db):
        ok, err = trades._check_roster_after_trade(
            team_id=1,
            leaving_players=[_leaving_team("T1")],
            arriving_players=[_arriving_team("T2")],
        )
        assert ok is True
        assert err is None
