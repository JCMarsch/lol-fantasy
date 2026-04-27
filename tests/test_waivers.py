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


def _seed_three_teams(db):
    """Set up 3 teams with initial priority A=1, B=2, C=3 and a player pool."""
    conn = db.get_db()
    conn.execute("INSERT INTO fantasy_teams (id, owner_name, team_name) VALUES (1, 'A', 'Alpha')")
    conn.execute("INSERT INTO fantasy_teams (id, owner_name, team_name) VALUES (2, 'B', 'Bravo')")
    conn.execute("INSERT INTO fantasy_teams (id, owner_name, team_name) VALUES (3, 'C', 'Charlie')")
    conn.executemany(
        "INSERT INTO waiver_priority (fantasy_team_id, priority_rank) VALUES (?, ?)",
        [(1, 1), (2, 2), (3, 3)],
    )
    conn.execute(
        "INSERT INTO players (id, player_name, team_name, role) VALUES (?, ?, ?, ?)",
        (100, "TargetMid", "KT", "Mid"),
    )
    # Charlie had TargetMid, then drops him into the waiver pool.
    conn.execute(
        "INSERT INTO draft_picks (fantasy_team_id, slot, player_id) VALUES (3, 'Mid', 100)"
    )
    conn.commit()
    conn.close()


def _open_waiver(db, *, player_id, dropped_by_team_id, expired=True):
    """Drop a player into waivers; `expired=True` backdates the window so
    process_waivers picks it up without force=True."""
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    start = (now - timedelta(hours=25)).isoformat() if expired else now.isoformat()
    end   = (now - timedelta(hours=1)).isoformat()  if expired else (now + timedelta(hours=24)).isoformat()
    conn = db.get_db()
    # Vacate the drop-owner's roster slot so _try_execute_claim can land the claim.
    conn.execute(
        "UPDATE draft_picks SET player_id = NULL WHERE fantasy_team_id = ? AND player_id = ?",
        (dropped_by_team_id, player_id),
    )
    conn.execute(
        """
        INSERT INTO waivers (player_id, dropped_by_team_id, date_dropped, expires_at, status)
        VALUES (?, ?, ?, ?, 'pending')
        """,
        (player_id, dropped_by_team_id, start, end),
    )
    conn.commit()
    conn.close()


def _insert_claim(db, *, player_id, claiming_team_id, target_slot, drop_player_id=None):
    from datetime import datetime, timezone
    db.insert_waiver_claim(
        player_id=player_id,
        claiming_team_id=claiming_team_id,
        target_slot=target_slot,
        drop_player_id=drop_player_id,
        submitted_at=datetime.now(timezone.utc).isoformat(),
    )


def _priority(db):
    conn = db.get_db()
    rows = conn.execute(
        "SELECT fantasy_team_id, priority_rank FROM waiver_priority ORDER BY priority_rank"
    ).fetchall()
    conn.close()
    return {r["fantasy_team_id"]: r["priority_rank"] for r in rows}


class TestWaiverPriorityDemotion:
    """After a successful waiver claim, the winning team must drop to the
    bottom of waiver_priority and the other teams must promote contiguously."""

    def test_highest_priority_team_winning_claim_drops_to_bottom(self, in_memory_db, monkeypatch):
        monkeypatch.setattr(waivers, "db", in_memory_db)
        _seed_three_teams(in_memory_db)
        _open_waiver(in_memory_db, player_id=100, dropped_by_team_id=3, expired=True)
        # Alpha (rank 1) is the only claimant.
        _insert_claim(in_memory_db, player_id=100, claiming_team_id=1, target_slot="Mid")

        successful = waivers.process_waivers()
        assert successful == 1

        # Alpha should now be at the bottom (rank 3); Bravo & Charlie shift up.
        assert _priority(in_memory_db) == {2: 1, 3: 2, 1: 3}

    def test_contested_claim_demotes_only_the_winner(self, in_memory_db, monkeypatch):
        monkeypatch.setattr(waivers, "db", in_memory_db)
        _seed_three_teams(in_memory_db)
        _open_waiver(in_memory_db, player_id=100, dropped_by_team_id=3, expired=True)
        _insert_claim(in_memory_db, player_id=100, claiming_team_id=2, target_slot="Mid")  # Bravo (rank 2)
        _insert_claim(in_memory_db, player_id=100, claiming_team_id=1, target_slot="Mid")  # Alpha (rank 1 — wins)

        successful = waivers.process_waivers()
        assert successful == 1

        # Alpha wins (rank 1 beats rank 2) → Alpha to bottom. Losing Bravo keeps
        # its relative position (now rank 1 since Alpha moved down).
        pri = _priority(in_memory_db)
        assert pri[1] == 3, f"Alpha should be bottom, got {pri}"
        assert pri[2] == 1, f"Bravo should be rank 1 now, got {pri}"
        assert pri[3] == 2, f"Charlie should fill the middle, got {pri}"

    def test_force_processing_also_demotes(self, in_memory_db, monkeypatch):
        """Admin force-process (process_waivers(force=True)) must still demote."""
        monkeypatch.setattr(waivers, "db", in_memory_db)
        _seed_three_teams(in_memory_db)
        _open_waiver(in_memory_db, player_id=100, dropped_by_team_id=3, expired=False)
        _insert_claim(in_memory_db, player_id=100, claiming_team_id=1, target_slot="Mid")

        successful = waivers.process_waivers(force=True)
        assert successful == 1
        assert _priority(in_memory_db) == {2: 1, 3: 2, 1: 3}

    def test_free_agent_pickup_demotes_to_bottom(self, in_memory_db, monkeypatch):
        """Instant free-agent pickups must demote too — otherwise a team at
        rank 1 can keep rank 1 forever by preferring free agents over
        contested waivers."""
        monkeypatch.setattr(waivers, "db", in_memory_db)
        _seed_three_teams(in_memory_db)
        conn = in_memory_db.get_db()
        conn.execute(
            "INSERT INTO players (id, player_name, team_name, role) VALUES (200, 'FreeMid', 'NS', 'Mid')"
        )
        # Slot is open on Alpha (team 1).
        conn.commit()
        conn.close()

        ok, err = waivers.pickup_free_agent(
            player_id=200, claiming_team_id=1, target_slot="Mid", drop_player_id=None
        )
        assert ok, err
        assert _priority(in_memory_db) == {2: 1, 3: 2, 1: 3}

    def test_free_team_pickup_demotes_to_bottom(self, in_memory_db, monkeypatch):
        """Instant team-pick pickups demote the acquiring team too."""
        monkeypatch.setattr(waivers, "db", in_memory_db)
        _seed_three_teams(in_memory_db)
        # Alpha's Team slot is empty; pick up KT with no contention.
        ok, err = waivers.pickup_free_team(
            team_pick="DRX", claiming_team_id=1, drop_existing=False
        )
        assert ok, err
        assert _priority(in_memory_db) == {2: 1, 3: 2, 1: 3}
