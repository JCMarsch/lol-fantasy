from services import queued_moves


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


class TestProcessQueuedMovesTypesFilter:
    def _install_execute_stub(self, monkeypatch):
        calls = []

        def fake_execute(move_type, team_id, payload):
            calls.append(move_type)
            return True, None

        monkeypatch.setattr(queued_moves, "_execute", fake_execute)
        return calls

    def _seed_moves(self, db_mod, move_types):
        """Insert rows directly so we don't depend on queued_moves.db being the
        same module instance the fixture reloaded."""
        conn = db_mod.get_db()
        conn.execute("INSERT INTO fantasy_teams (id, owner_name, team_name) VALUES (1, 'A', 'T1')")
        for t in move_types:
            conn.execute(
                """INSERT INTO queued_moves
                   (move_type, fantasy_team_id, user_id, payload, queued_at, status)
                   VALUES (?, 1, NULL, '{}', '2026-01-01T00:00:00+00:00', 'pending')""",
                (t,),
            )
        conn.commit()
        conn.close()

    def test_types_filter_limits_to_requested_move_types(self, in_memory_db, monkeypatch):
        calls = self._install_execute_stub(monkeypatch)
        self._seed_moves(in_memory_db, ["drop", "waiver_claim", "pickup", "waiver_claim_team"])
        monkeypatch.setattr(queued_moves, "db", in_memory_db)

        executed = queued_moves.process_queued_moves(
            types={"waiver_claim", "waiver_claim_team"}
        )

        assert executed == 2
        assert calls == ["waiver_claim", "waiver_claim_team"]

        conn = in_memory_db.get_db()
        statuses = {
            r["move_type"]: r["status"]
            for r in conn.execute("SELECT move_type, status FROM queued_moves").fetchall()
        }
        conn.close()
        assert statuses["waiver_claim"] == "executed"
        assert statuses["waiver_claim_team"] == "executed"
        assert statuses["drop"] == "pending", "non-matching types must remain pending"
        assert statuses["pickup"] == "pending"

    def test_no_filter_processes_everything(self, in_memory_db, monkeypatch):
        calls = self._install_execute_stub(monkeypatch)
        self._seed_moves(in_memory_db, ["drop", "waiver_claim"])
        monkeypatch.setattr(queued_moves, "db", in_memory_db)

        executed = queued_moves.process_queued_moves()

        assert executed == 2
        assert sorted(calls) == ["drop", "waiver_claim"]
