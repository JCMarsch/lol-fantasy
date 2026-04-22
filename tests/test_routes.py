"""Smoke tests for Flask routes.

These catch regressions where a route renders with a raw `sqlite3.Row`
but calls `.get()` on it — the exact class of bug that took
/player/<name> down in prod. We exercise each route end-to-end with a
logged-in session against a scratch DB, so any uncaught exception in
the view function surfaces as a test failure rather than a 500 in prod.
"""

import database as _db_preload  # noqa: F401  (ensures package importable)


def _login(client, user_id=1, team_id=1, is_admin=True):
    with client.session_transaction() as sess:
        sess["user_id"] = user_id
        sess["username"] = "tester"
        sess["is_admin"] = is_admin
        sess["fantasy_team_id"] = team_id


def _seed_player(db, name="Effort", team="KT Rolster", role="Support"):
    db.upsert_player(name, team, role)


def test_player_detail_renders_for_known_player(app_client):
    client, app_mod = app_client
    _seed_player(app_mod.db)
    _login(client)

    resp = client.get("/player/Effort")

    assert resp.status_code == 200, (
        f"expected 200, got {resp.status_code}. Body: {resp.data[:400]!r}"
    )
    assert b"Effort" in resp.data


def test_player_detail_redirects_for_unknown_player(app_client):
    client, _ = app_client
    _login(client)

    resp = client.get("/player/NotARealPlayer")

    assert resp.status_code == 302
    assert "/players" in resp.headers["Location"]


def test_player_detail_requires_login(app_client):
    client, app_mod = app_client
    _seed_player(app_mod.db)

    resp = client.get("/player/Effort")

    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_admin_force_process_drains_queued_waiver_claims(app_client):
    """Regression: force-process must materialise lock-window queued claims first.

    Before the fix, a claim queued during the lock window stayed in
    queued_moves and was invisible to process_waivers, so force-process
    would clear the waiver with no winner. The right behaviour is to
    drain waiver_claim moves into waiver_claims first, then process.
    """
    client, app_mod = app_client
    db = app_mod.db

    conn = db.get_db()
    conn.execute("INSERT INTO fantasy_teams (id, owner_name, team_name) VALUES (1, 'A', 'T1')")
    conn.execute("INSERT INTO fantasy_teams (id, owner_name, team_name) VALUES (2, 'B', 'T2')")
    # Player 100 is on waivers (dropped by team 2).
    conn.execute(
        "INSERT INTO players (id, player_name, team_name, role) VALUES (100, 'Diable', 'BNK', 'ADC')"
    )
    conn.execute(
        """
        INSERT INTO waivers (id, player_id, dropped_by_team_id, date_dropped, expires_at, status)
        VALUES (1, 100, 2, '2026-01-01T00:00:00+00:00', '2026-01-02T00:00:00+00:00', 'pending')
        """
    )
    # Team 1's ADC slot is empty, ready to receive the claim.
    conn.execute(
        "INSERT INTO draft_picks (fantasy_team_id, slot, player_id) VALUES (1, 'ADC', NULL)"
    )
    conn.execute(
        "INSERT INTO waiver_priority (fantasy_team_id, priority_rank) VALUES (1, 1)"
    )
    # Team 1 has a lock-window claim sitting in queued_moves (not waiver_claims).
    conn.execute(
        """INSERT INTO queued_moves
           (move_type, fantasy_team_id, user_id, payload, queued_at, status)
           VALUES ('waiver_claim', 1, NULL,
                   '{"player_id": 100, "target_slot": "ADC", "drop_player_id": null}',
                   '2026-01-01T00:00:00+00:00', 'pending')"""
    )
    conn.commit()
    conn.close()

    _login(client, user_id=1, team_id=1, is_admin=True)
    resp = client.post("/admin/process-waivers", data={"force": "1"})
    assert resp.status_code in (302, 303)

    conn = db.get_db()
    adc = conn.execute(
        "SELECT player_id FROM draft_picks WHERE fantasy_team_id = 1 AND slot = 'ADC'"
    ).fetchone()["player_id"]
    waiver_status = conn.execute(
        "SELECT status FROM waivers WHERE id = 1"
    ).fetchone()["status"]
    queued_status = conn.execute(
        "SELECT status FROM queued_moves WHERE move_type = 'waiver_claim'"
    ).fetchone()["status"]
    conn.close()

    assert adc == 100, "Diable should have been awarded to team 1 via the queued claim"
    assert waiver_status == "cleared"
    assert queued_status == "executed"
