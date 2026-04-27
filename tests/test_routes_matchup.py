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


def test_matchup_detail_renders_full_roster_when_no_scores_yet(app_client):
    """Regression: at the start of a week with zero fantasy_scores rows, the
    matchup table must still show every roster slot. Previously the
    team_week_scores query was sourced FROM fantasy_scores so the page showed
    an empty roster and 0 projected points until the first game landed."""
    client, app_mod = app_client
    db = app_mod.db

    conn = db.get_db()
    c = conn.cursor()
    c.execute("INSERT INTO fantasy_teams (id, owner_name, team_name) VALUES (1, 'A', 'Alpha')")
    c.execute("INSERT INTO fantasy_teams (id, owner_name, team_name) VALUES (2, 'B', 'Bravo')")
    c.execute("INSERT INTO users (id, username, password_hash, is_admin, fantasy_team_id) VALUES (1, 'admin', 'x', 1, NULL)")
    for pid, name, role in [
        (1, "Zeus", "Top"), (2, "Oner", "Jungle"), (3, "Faker", "Mid"),
        (4, "Gumayusi", "ADC"), (5, "Keria", "Support"),
    ]:
        c.execute(
            "INSERT INTO players (id, player_name, team_name, role) VALUES (?, ?, ?, ?)",
            (pid, name, "T1", role),
        )
    for slot, pid in [("Top", 1), ("Jungle", 2), ("Mid", 3), ("ADC", 4), ("Support", 5)]:
        c.execute(
            "INSERT INTO draft_picks (fantasy_team_id, slot, player_id) VALUES (1, ?, ?)",
            (slot, pid),
        )
    c.execute("INSERT INTO draft_picks (fantasy_team_id, slot, player_id, team_pick) VALUES (1, 'Team', NULL, 'T1')")
    # Pending matchup (no scores yet, week not started).
    c.execute(
        """INSERT INTO matchups (id, week_number, home_team_id, away_team_id,
             home_points, away_points, winner_team_id, status, match_type)
             VALUES (1, 1, 1, 2, 0, 0, NULL, 'pending', 'regular')"""
    )
    conn.commit()
    conn.close()

    with client.session_transaction() as sess:
        sess["user_id"] = 1
        sess["username"] = "admin"
        sess["is_admin"] = True
        sess["fantasy_team_id"] = None

    resp = client.get("/matchup/1")
    assert resp.status_code == 200
    # Every Alpha roster member must appear in the matchup table even with
    # zero scored games.
    for name in (b"Zeus", b"Oner", b"Faker", b"Gumayusi", b"Keria"):
        assert name in resp.data, f"expected {name!r} in matchup table at start-of-week"


def test_player_detail_projection_uses_form_under_split_filter(app_client):
    """Regression: visiting /player/<name> defaults to the current-split
    historical view but the forward-looking projection panel must still pull
    from the player_form row. Previously the route nullified `form` whenever
    a split filter was active, so the projection panel rendered ppg/ppw/ros
    as 0 for every player on the default page load."""
    client, app_mod = app_client
    db = app_mod.db

    conn = db.get_db()
    c = conn.cursor()
    c.execute("INSERT INTO users (id, username, password_hash, is_admin, fantasy_team_id) VALUES (1, 'admin', 'x', 1, NULL)")
    c.execute(
        "INSERT INTO players (id, player_name, team_name, role) VALUES (1, 'Faker', 'T1', 'Mid')"
    )
    # Form row with non-zero averages.
    c.execute(
        """INSERT INTO player_form (player_name, season_avg, last_3_avg, form_indicator,
             last_updated, avg_ppg_wins, avg_ppg_losses)
             VALUES ('Faker', 18.0, 22.0, 'up', '2026-04-20T00:00:00Z', 24.0, 12.0)"""
    )
    # One game so split-detection finds a current split.
    c.execute(
        """INSERT INTO game_results (date, player_name, team_name, kills, deaths,
             assists, cs, win, game_id, opponent_name, series_game_number)
             VALUES ('2026-04-20', 'Faker', 'T1', 5, 1, 8, 280, 1, 'g1', 'HLE', 1)"""
    )
    conn.commit()
    conn.close()

    with client.session_transaction() as sess:
        sess["user_id"] = 1
        sess["username"] = "admin"
        sess["is_admin"] = True
        sess["fantasy_team_id"] = None

    # Test both default landing (split=current) and explicit all-time —
    # projection ppg must be non-zero in BOTH because form is real.
    for path in ("/player/Faker", "/player/Faker?split=all"):
        resp = client.get(path)
        assert resp.status_code == 200
        # ppg = w_l3*22 + w_avg*18 (no vs_opp_avg) ≈ 20.4. Look for any
        # non-zero ppg value rendered between the gold-styled span tags
        # immediately above an "Est. PPG" / pts-per-game label.
        html = resp.data.decode("utf-8", errors="replace")
        # The ppg block is the first projection row — look for a number > 0
        # between the projection ppg div and its label.
        import re
        m = re.search(
            r"font-weight:700;color:var\(--gold\);\">([0-9.]+)</div>",
            html,
        )
        assert m is not None, f"could not find projection ppg in HTML for {path}"
        ppg_value = float(m.group(1))
        assert ppg_value > 0, (
            f"Projection ppg for Faker is {ppg_value} on {path} — "
            f"form was likely null'd by the split filter"
        )
