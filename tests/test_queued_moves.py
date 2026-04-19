import queued_moves


class TestLabelFor:
    def test_known_move_types(self):
        assert queued_moves.label_for("drop") == "Drop player"
        assert queued_moves.label_for("drop_team") == "Drop team pick"
        assert queued_moves.label_for("waiver_claim") == "Waiver claim"
        assert queued_moves.label_for("pickup") == "Free-agent pickup"

    def test_unknown_move_type_titleised(self):
        assert queued_moves.label_for("custom_thing") == "Custom Thing"

    def test_empty_string(self):
        assert queued_moves.label_for("") == ""
