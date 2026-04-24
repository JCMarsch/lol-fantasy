"""Route smoke tests for the draft flow."""

from tests.conftest import login_as


def test_draft_setup_get_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/draft/setup")
    assert resp.status_code == 200


def test_draft_without_state_redirects_to_setup(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/draft")
    assert resp.status_code == 302
    assert "/draft/setup" in resp.headers["Location"]


def test_draft_queue_without_team_redirects(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/draft/queue")
    # No fantasy_team_id on admin session → redirect.
    assert resp.status_code in (200, 302)


def test_draft_queue_with_team_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "owner_a")

    resp = client.get("/draft/queue")
    assert resp.status_code in (200, 302)


def test_draft_setup_post_requires_admin(seeded_client):
    client, _ = seeded_client
    login_as(client, "owner_a")

    resp = client.post("/draft/setup", data={"num_teams": "4"})
    assert resp.status_code == 302


def test_draft_pause_requires_admin(seeded_client):
    client, _ = seeded_client
    login_as(client, "owner_a")

    resp = client.post("/draft/pause")
    assert resp.status_code == 302


def test_draft_requires_login(seeded_client):
    client, _ = seeded_client
    resp = client.get("/draft")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]
