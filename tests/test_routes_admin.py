"""Route smoke tests for the admin section.

These are authorization checks — does the route gate on admin — and 200-or-redirect
smoke tests for the common admin screens. Destructive admin actions (refresh,
restore-from-prod, force-process-waivers) are NOT exercised here beyond the
existing test_admin_force_process_drains_queued_waiver_claims coverage.
"""

from tests.conftest import login_as


def test_admin_dashboard_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/admin")
    assert resp.status_code == 200


def test_admin_dashboard_non_admin_redirects(seeded_client):
    client, _ = seeded_client
    login_as(client, "owner_a")

    resp = client.get("/admin")
    assert resp.status_code == 302


def test_admin_league_settings_get_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/admin/league-settings")
    assert resp.status_code == 200


def test_admin_league_settings_non_admin_redirects(seeded_client):
    client, _ = seeded_client
    login_as(client, "owner_a")

    resp = client.get("/admin/league-settings")
    assert resp.status_code == 302


def test_admin_settings_get_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/admin/settings")
    assert resp.status_code in (200, 302)


def test_admin_add_team_post_requires_admin(seeded_client):
    client, _ = seeded_client
    login_as(client, "owner_a")

    resp = client.post("/admin/add-team", data={"owner_name": "X", "team_name": "Y"})
    assert resp.status_code == 302


def test_admin_add_team_post_admin_redirects_back(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.post("/admin/add-team", data={"owner_name": "New Owner", "team_name": "New Team"})
    assert resp.status_code == 302


def test_admin_rename_team_post_requires_admin(seeded_client):
    client, _ = seeded_client
    login_as(client, "owner_a")

    resp = client.post("/admin/teams/1/rename", data={"team_name": "Hostile Rename"})
    assert resp.status_code == 302


def test_admin_create_user_requires_admin(seeded_client):
    client, _ = seeded_client
    login_as(client, "owner_a")

    resp = client.post("/admin/users", data={"username": "x", "password": "xxxxx"})
    assert resp.status_code == 302
