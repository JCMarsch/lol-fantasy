"""Route smoke tests for trade flows."""

from tests.conftest import login_as


def test_trades_page_renders(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/trades")
    assert resp.status_code == 200


def test_trades_page_requires_login(seeded_client):
    client, _ = seeded_client
    resp = client.get("/trades")
    assert resp.status_code == 302


def test_trade_offer_get_for_owner(seeded_client):
    client, _ = seeded_client
    login_as(client, "owner_a")

    resp = client.get("/trades/offer")
    assert resp.status_code == 200


def test_trade_offer_get_admin_without_team_redirects(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/trades/offer")
    # Admin has no fantasy_team_id — route redirects with a flash.
    assert resp.status_code == 302


def test_trade_detail_unknown_redirects(seeded_client):
    client, _ = seeded_client
    login_as(client, "admin")

    resp = client.get("/trades/99999")
    assert resp.status_code == 302


def test_trade_respond_requires_login(seeded_client):
    client, _ = seeded_client
    resp = client.post("/trades/1/respond", data={"action": "reject"})
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_trade_veto_requires_login(seeded_client):
    client, _ = seeded_client
    resp = client.post("/trades/1/veto", data={"vote": "approve"})
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]
