from services import legacy_draft as draft


class TestPickToTeam:
    def test_round_one_forward(self):
        team_order = [1, 2, 3, 4, 5, 6]
        # Picks 0..5 go in order
        assert [draft.pick_to_team(i, team_order) for i in range(6)] == [1, 2, 3, 4, 5, 6]

    def test_round_two_reverses(self):
        team_order = [1, 2, 3, 4, 5, 6]
        # Picks 6..11 reverse
        assert [draft.pick_to_team(i, team_order) for i in range(6, 12)] == [6, 5, 4, 3, 2, 1]

    def test_round_three_forward_again(self):
        team_order = [1, 2, 3, 4, 5, 6]
        assert [draft.pick_to_team(i, team_order) for i in range(12, 18)] == [1, 2, 3, 4, 5, 6]

    def test_single_team(self):
        assert draft.pick_to_team(0, [42]) == 42
        assert draft.pick_to_team(5, [42]) == 42


class TestFullOrder:
    def test_length_is_teams_times_slots(self):
        state = {"team_order": [1, 2, 3, 4, 5, 6]}
        # 6 teams × 7 slots = 42 picks
        assert len(draft.full_order(state)) == 42

    def test_pick_numbers_are_sequential(self):
        state = {"team_order": [1, 2, 3]}
        order = draft.full_order(state)
        assert [pn for pn, _ in order] == list(range(len(order)))

    def test_snake_pattern_holds(self):
        state = {"team_order": [10, 20, 30]}
        order = draft.full_order(state)
        # Round 1: 10,20,30  Round 2: 30,20,10  Round 3: 10,20,30
        assert [t for _, t in order[:9]] == [10, 20, 30, 30, 20, 10, 10, 20, 30]


class TestCurrentPickInfo:
    def test_returns_pick_and_team(self):
        state = {"current_pick": 7, "team_order": [1, 2, 3, 4, 5, 6]}
        pick, team_id = draft.current_pick_info(state)
        assert pick == 7
        # Pick 7 is in round 2 (reversed), pos 1 → team_order[6-1-1] = team_order[4] = 5
        assert team_id == 5
