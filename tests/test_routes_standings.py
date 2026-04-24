"""Route smoke tests for standings, team/player views, and scores."""

from tests.conftest import login_as


def test_standings_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/")
    assert resp.status_code == 200
    assert b"Blast Zone" in resp.data
    assert b"Dragon Soul" in resp.data


def test_standings_requires_login(seeded_client):
    client, _ = seeded_client
    resp = client.get("/")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_my_team_redirects_to_team_detail(seeded_client):
    client, _ = seeded_client
    login_as(client, "owner_a")

    resp = client.get("/my-team")
    assert resp.status_code == 302
    assert "Blast" in resp.headers["Location"]


def test_my_team_no_team_redirects_to_standings(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/my-team")
    assert resp.status_code == 302


def test_players_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/players")
    assert resp.status_code == 200
    assert b"Faker" in resp.data


def test_team_detail_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "owner_a")

    resp = client.get("/team/Blast Zone")
    assert resp.status_code == 200
    assert b"Blast Zone" in resp.data


def test_team_detail_unknown_team_redirects(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/team/NotATeam")
    assert resp.status_code == 302


def test_pro_team_detail_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/pro-team/T1")
    assert resp.status_code in (200, 302)


def test_scores_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/scores")
    assert resp.status_code == 200
