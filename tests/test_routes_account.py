"""Route smoke tests for account, notifications, and schedule pages."""

from tests.conftest import login_as


def test_account_get_renders_for_owner(seeded_client):
    client, _ = seeded_client
    login_as(client, "owner_a")

    resp = client.get("/account")
    assert resp.status_code == 200


def test_account_get_renders_for_admin_without_team(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/account")
    assert resp.status_code == 200


def test_account_post_username_change_redirects(seeded_client):
    client, _ = seeded_client
    login_as(client, "owner_a")

    resp = client.post("/account", data={"action": "username", "username": "owner_a_renamed"})
    assert resp.status_code == 302


def test_account_post_team_name_change_redirects(seeded_client):
    client, _ = seeded_client
    login_as(client, "owner_a")

    resp = client.post("/account", data={"action": "team_name", "team_name": "Blast Zone Reborn"})
    assert resp.status_code == 302


def test_account_requires_login(seeded_client):
    client, _ = seeded_client
    resp = client.get("/account")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_notifications_page_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "owner_a")

    resp = client.get("/notifications")
    assert resp.status_code == 200


def test_notifications_requires_team(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/notifications")
    assert resp.status_code == 302


def test_schedule_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/schedule")
    assert resp.status_code == 200
