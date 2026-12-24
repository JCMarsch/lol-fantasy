"""The invented 2026 season has to look like a real one: its points are what the 2026 app gives.

This test needs the old modules. It goes when they go.
"""

import sqlite3

import database
from services import legacy_scoring


def test_the_points_are_those_of_the_2026_app(old_season, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(old_season / "old.db"))
    monkeypatch.setattr(legacy_scoring, "PLAYER_WEIGHTS", dict(legacy_scoring.PLAYER_WEIGHTS))
    monkeypatch.setattr(legacy_scoring, "TEAM_WEIGHTS", dict(legacy_scoring.TEAM_WEIGHTS))
    legacy_scoring.apply_weights(database.get_league_settings())
    conn = sqlite3.connect(old_season / "old.db")
    scores = "SELECT date, fantasy_team_id, slot, player_name, ROUND(points, 2) FROM fantasy_scores ORDER BY 1, 2, 3"
    before = conn.execute(scores).fetchall()
    for (day,) in conn.execute("SELECT DISTINCT date FROM game_results").fetchall():
        legacy_scoring.calculate_scores(day)
    assert conn.execute(scores).fetchall() == before and len(before) > 1000
    conn.close()


def test_the_tables_are_those_of_the_2026_app(old_season, in_memory_db):
    def columns(path):
        conn = sqlite3.connect(path)
        tables = [row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        found = {table: [tuple(row[1:]) for row in conn.execute(f"PRAGMA table_info({table})")] for table in tables}
        conn.close()
        return found

    assert columns(old_season / "old.db") == columns(in_memory_db.get_db_path())
