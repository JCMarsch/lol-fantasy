from datetime import datetime, timezone

import pytest

from services import waivers


def _seed(db):
    """Insert minimal fixture data — two teams, a handful of players."""
    conn = db.get_db()
    conn.execute("INSERT INTO fantasy_teams (id, owner_name, team_name) VALUES (1, 'Alice', 'A')")
    conn.execute("INSERT INTO fantasy_teams (id, owner_name, team_name) VALUES (2, 'Bob', 'B')")
    conn.executemany(
        "INSERT INTO players (id, player_name, team_name, role) VALUES (?, ?, ?, ?)",
        [
            (10, "OldMid",  "T1",      "Mid"),
            (11, "Chovy",   "GEN",     "Mid"),
            (12, "Viper",   "HLE",     "ADC"),
            (20, "NewMid",  "KT",      "Mid"),
            (21, "NewADC",  "NS",      "ADC"),
        ],
    )
    conn.commit()
    conn.close()


def _put_on_roster(db, team_id, slot, player_id):
    conn = db.get_db()
    conn.execute(
        """
        INSERT INTO draft_picks (fantasy_team_id, slot, player_id) VALUES (?, ?, ?)
        ON CONFLICT(fantasy_team_id, slot) DO UPDATE SET player_id = excluded.player_id
        """,
        (team_id, slot, player_id),
    )
    conn.commit()
    conn.close()


def _claim(*, team_id, player_id, target_slot, drop_player_id=None):
    return {
        "team_pick": None,
        "claiming_team_id": team_id,
        "player_id": player_id,
        "target_slot": target_slot,
        "drop_player_id": drop_player_id,
    }


@pytest.fixture
def seeded_db(in_memory_db):
    _seed(in_memory_db)
    return in_memory_db


class TestTryExecuteClaimDropSafety:
    def test_failed_claim_on_occupied_slot_does_not_drop_player(self, seeded_db):
        """Regression: target slot occupied by a third player must leave the drop target on the roster.

        Before the fix, the drop was performed *before* validating the target
        slot, so a failed claim still stripped the dropped player.
        """
        _put_on_roster(seeded_db, team_id=1, slot="Mid", player_id=11)  # Chovy holds Mid
        _put_on_roster(seeded_db, team_id=1, slot="ADC", player_id=12)  # Viper holds ADC

        conn = seeded_db.get_db()
        claim = _claim(team_id=1, player_id=20, target_slot="Mid", drop_player_id=12)
        ok = waivers._try_execute_claim(claim, conn, datetime.now(timezone.utc))
        conn.commit()
        conn.close()

        conn = seeded_db.get_db()
        roster = {r["slot"]: r["player_id"] for r in conn.execute(
            "SELECT slot, player_id FROM draft_picks WHERE fantasy_team_id = 1"
        ).fetchall()}
        new_waivers = conn.execute(
            "SELECT COUNT(*) AS n FROM waivers WHERE player_id = 12 AND status = 'pending'"
        ).fetchone()["n"]
        conn.close()

        assert ok is False
        assert roster["ADC"] == 12, "Viper must still be on the roster after a failed claim"
        assert roster["Mid"] == 11, "Chovy must still be in Mid after a failed claim"
        assert new_waivers == 0, "Failed claim must not leak a waiver row for the drop target"

    def test_successful_claim_with_drop_swaps_slots_and_creates_waiver(self, seeded_db):
        _put_on_roster(seeded_db, team_id=1, slot="Mid", player_id=10)  # OldMid holds Mid

        conn = seeded_db.get_db()
        claim = _claim(team_id=1, player_id=20, target_slot="Mid", drop_player_id=10)
        ok = waivers._try_execute_claim(claim, conn, datetime.now(timezone.utc))
        conn.commit()
        conn.close()

        conn = seeded_db.get_db()
        mid = conn.execute(
            "SELECT player_id FROM draft_picks WHERE fantasy_team_id = 1 AND slot = 'Mid'"
        ).fetchone()["player_id"]
        dropped_waiver = conn.execute(
            "SELECT dropped_by_team_id, status FROM waivers WHERE player_id = 10"
        ).fetchone()
        conn.close()

        assert ok is True
        assert mid == 20, "NewMid should now hold Mid slot"
        assert dropped_waiver is not None
        assert dropped_waiver["dropped_by_team_id"] == 1
        assert dropped_waiver["status"] == "pending"

    def test_drop_target_already_off_roster_is_noop(self, seeded_db):
        _put_on_roster(seeded_db, team_id=1, slot="Mid", player_id=11)  # Chovy holds Mid
        # Team claims NewMid dropping OldMid — but OldMid was never on team 1's roster.

        conn = seeded_db.get_db()
        claim = _claim(team_id=1, player_id=20, target_slot="Mid", drop_player_id=10)
        ok = waivers._try_execute_claim(claim, conn, datetime.now(timezone.utc))
        conn.commit()
        conn.close()

        conn = seeded_db.get_db()
        roster = {r["slot"]: r["player_id"] for r in conn.execute(
            "SELECT slot, player_id FROM draft_picks WHERE fantasy_team_id = 1"
        ).fetchall()}
        waiver_rows = conn.execute("SELECT COUNT(*) AS n FROM waivers").fetchone()["n"]
        conn.close()

        assert ok is False
        assert roster["Mid"] == 11, "Chovy must still be in Mid"
        assert waiver_rows == 0, "No waiver rows should have been inserted"

    def test_simple_claim_into_empty_slot_no_drop(self, seeded_db):
        # Team 1 has no one at ADC; claim NewADC straight in.
        conn = seeded_db.get_db()
        claim = _claim(team_id=1, player_id=21, target_slot="ADC", drop_player_id=None)
        ok = waivers._try_execute_claim(claim, conn, datetime.now(timezone.utc))
        conn.commit()
        conn.close()

        conn = seeded_db.get_db()
        adc = conn.execute(
            "SELECT player_id FROM draft_picks WHERE fantasy_team_id = 1 AND slot = 'ADC'"
        ).fetchone()["player_id"]
        waiver_rows = conn.execute("SELECT COUNT(*) AS n FROM waivers").fetchone()["n"]
        conn.close()

        assert ok is True
        assert adc == 21
        assert waiver_rows == 0
