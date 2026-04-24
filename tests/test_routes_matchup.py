"""Route smoke + content tests for matchup, power rankings, playoffs, recap.

The /matchup/<id> content assertions below exercise the _build_debrief path,
which Stage 3 of the refactor will extract into debrief.py. The asserts lock
in the template's current debrief output so extraction is detectably safe.
"""

from tests.conftest import login_as


def test_matchup_detail_completed_renders_with_debrief(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/matchup/1")
    assert resp.status_code == 200
    # Both team names must appear in the debrief.
    assert b"Blast Zone" in resp.data
    assert b"Dragon Soul" in resp.data


def test_matchup_detail_unknown_redirects(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/matchup/999")
    assert resp.status_code == 302


def test_matchup_detail_requires_login(seeded_client):
    client, _ = seeded_client

    resp = client.get("/matchup/1")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_current_matchup_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "owner_a")

    resp = client.get("/current-matchup")
    # May redirect if no matchup is current for today's date; should not 500.
    assert resp.status_code in (200, 302)


def test_power_rankings_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/power-rankings")
    assert resp.status_code == 200


def test_playoffs_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/playoffs")
    assert resp.status_code in (200, 302)


def test_season_recap_renders(seeded_client):
    """Exercises season_recap() end-to-end — Stage 4 extracts this into recap.py.

    Even with sparse seed data the route must 200 and the template must emit
    its section headings. The exact award winners are implementation details;
    we only lock the structural labels so the extraction doesn't regress them.
    """
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/recap")
    assert resp.status_code == 200
    assert b"Champion" in resp.data
    assert b"Most Consistent" in resp.data
    assert b"Best Trade" in resp.data
    assert b"Waiver Wire King" in resp.data


def test_draft_recap_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/draft/recap")
    assert resp.status_code in (200, 302)
