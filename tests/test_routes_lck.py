"""Route smoke tests for LCK / pro views."""

from tests.conftest import login_as


def test_lck_results_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/lck")
    assert resp.status_code == 200


def test_lck_schedule_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/lck/schedule")
    assert resp.status_code == 200


def test_lck_standings_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/lck/standings")
    assert resp.status_code == 200
    assert b"T1" in resp.data


def test_lck_game_detail_unknown_tolerated(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/lck/game/does-not-exist")
    # Should not 500 — route either 200s with a "no data" template or redirects.
    assert resp.status_code in (200, 302, 404)


def test_lck_requires_login(seeded_client):
    client, _ = seeded_client
    resp = client.get("/lck")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]
