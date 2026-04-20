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
