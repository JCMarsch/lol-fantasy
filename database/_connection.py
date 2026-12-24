"""SQLite connection factory and schema migration for the fantasy app.

All other `database.*` submodules import `get_db()` from here. `init_db()`
creates tables on first run and applies inline `ALTER TABLE` migrations
against an existing DB.
"""

import sqlite3
import os


_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_db_path():
    """Where the SQLite file lives. Defaults to lol_fantasy.db in the project root.

    Read on every call, not once at import: tests switch DATABASE_PATH between
    test cases, and a path remembered from import time would send their writes
    to whichever database happened to be configured first.
    """
    return os.environ.get("DATABASE_PATH") or os.path.join(_PROJECT_ROOT, "lol_fantasy.db")


def get_db():
    conn = sqlite3.connect(get_db_path(), timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    # Enable WAL mode once at startup — persists in the DB file
    _setup = sqlite3.connect(get_db_path(), timeout=20)
    _setup.execute("PRAGMA journal_mode=WAL")
    _setup.execute("PRAGMA synchronous=NORMAL")  # safe with WAL, faster than FULL
    _setup.close()
    conn = get_db()
    c = conn.cursor()

    c.execute("""
        CREATE TABLE IF NOT EXISTS fantasy_teams (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_name  TEXT NOT NULL,
            team_name   TEXT NOT NULL UNIQUE
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS players (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            player_name TEXT NOT NULL UNIQUE,
            team_name   TEXT NOT NULL,
            role        TEXT NOT NULL CHECK(role IN ('Top','Jungle','Mid','ADC','Support'))
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS draft_picks (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            fantasy_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
            player_id       INTEGER REFERENCES players(id),
            team_pick       TEXT,
            slot            TEXT NOT NULL CHECK(slot IN ('Top','Jungle','Mid','ADC','Support','Flex','Team')),
            UNIQUE(fantasy_team_id, slot)
        )
    """)
    # Migration: add team_pick column to existing databases
    existing_cols = [r[1] for r in c.execute("PRAGMA table_info(draft_picks)").fetchall()]
    if "team_pick" not in existing_cols:
        c.execute("ALTER TABLE draft_picks ADD COLUMN team_pick TEXT")

    c.execute("""
        CREATE TABLE IF NOT EXISTS game_results (
            id                 INTEGER PRIMARY KEY AUTOINCREMENT,
            date               TEXT NOT NULL,
            player_name        TEXT NOT NULL,
            team_name          TEXT NOT NULL,
            kills              INTEGER DEFAULT 0,
            deaths             INTEGER DEFAULT 0,
            assists            INTEGER DEFAULT 0,
            cs                 INTEGER DEFAULT 0,
            win                INTEGER DEFAULT 0,
            first_blood        INTEGER DEFAULT 0,
            barons             INTEGER DEFAULT 0,
            dragons            INTEGER DEFAULT 0,
            game_id            TEXT UNIQUE,
            opponent_name      TEXT DEFAULT '',
            series_game_number INTEGER DEFAULT 1,
            champion           TEXT DEFAULT ''
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS fantasy_scores (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            date            TEXT NOT NULL,
            fantasy_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
            player_name     TEXT NOT NULL,
            slot            TEXT NOT NULL,
            points          REAL DEFAULT 0.0
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            username         TEXT NOT NULL UNIQUE,
            password_hash    TEXT NOT NULL,
            is_admin         INTEGER DEFAULT 0,
            fantasy_team_id  INTEGER REFERENCES fantasy_teams(id)
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS waivers (
            id                 INTEGER PRIMARY KEY AUTOINCREMENT,
            player_id          INTEGER NOT NULL REFERENCES players(id),
            dropped_by_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
            date_dropped       TEXT NOT NULL,
            expires_at         TEXT NOT NULL,
            status             TEXT NOT NULL DEFAULT 'pending'
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS waiver_claims (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            player_id        INTEGER NOT NULL REFERENCES players(id),
            claiming_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
            target_slot      TEXT NOT NULL,
            drop_player_id   INTEGER REFERENCES players(id),
            submitted_at     TEXT NOT NULL,
            status           TEXT NOT NULL DEFAULT 'pending'
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS waiver_priority (
            fantasy_team_id  INTEGER PRIMARY KEY REFERENCES fantasy_teams(id),
            priority_rank    INTEGER NOT NULL
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS matchups (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            week_number    INTEGER NOT NULL,
            home_team_id   INTEGER NOT NULL REFERENCES fantasy_teams(id),
            away_team_id   INTEGER NOT NULL REFERENCES fantasy_teams(id),
            home_points    REAL,
            away_points    REAL,
            winner_team_id INTEGER REFERENCES fantasy_teams(id),
            status         TEXT NOT NULL DEFAULT 'scheduled'
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS week_scores (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            week_number     INTEGER NOT NULL,
            fantasy_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
            total_points    REAL NOT NULL DEFAULT 0.0,
            UNIQUE(week_number, fantasy_team_id)
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS power_rankings (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            week_number     INTEGER NOT NULL,
            fantasy_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
            rank            INTEGER NOT NULL,
            weighted_score  REAL NOT NULL,
            previous_rank   INTEGER,
            blurb           TEXT,
            calculated_at   TEXT NOT NULL,
            UNIQUE(week_number, fantasy_team_id)
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS trades (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            offering_team_id  INTEGER NOT NULL REFERENCES fantasy_teams(id),
            receiving_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
            status            TEXT NOT NULL DEFAULT 'pending',
            offered_at        TEXT NOT NULL,
            resolved_at       TEXT
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS trade_players (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_id   INTEGER NOT NULL REFERENCES trades(id),
            player_id  INTEGER NOT NULL REFERENCES players(id),
            direction  TEXT NOT NULL
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS trade_votes (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_id       INTEGER NOT NULL REFERENCES trades(id),
            voting_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
            vote           TEXT NOT NULL,
            UNIQUE(trade_id, voting_team_id)
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS player_form (
            player_name     TEXT PRIMARY KEY,
            season_avg      REAL NOT NULL DEFAULT 0.0,
            last_3_avg      REAL NOT NULL DEFAULT 0.0,
            form_indicator  TEXT NOT NULL DEFAULT 'neutral',
            last_updated    TEXT NOT NULL,
            avg_ppg_wins    REAL NOT NULL DEFAULT 0.0,
            avg_ppg_losses  REAL NOT NULL DEFAULT 0.0
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            fantasy_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
            message         TEXT NOT NULL,
            created_at      TEXT NOT NULL,
            read            INTEGER NOT NULL DEFAULT 0
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS draft_queue (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            team_id   INTEGER NOT NULL REFERENCES fantasy_teams(id),
            player_id INTEGER NOT NULL REFERENCES players(id),
            rank      INTEGER NOT NULL DEFAULT 0,
            UNIQUE(team_id, player_id)
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS team_logos (
            team_name TEXT PRIMARY KEY,
            logo_url  TEXT NOT NULL
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS league_settings (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS queued_moves (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            move_type       TEXT NOT NULL,
            fantasy_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
            user_id         INTEGER REFERENCES users(id),
            payload         TEXT NOT NULL,
            queued_at       TEXT NOT NULL,
            status          TEXT NOT NULL DEFAULT 'pending',
            executed_at     TEXT,
            result_note     TEXT
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS pro_schedule (
            match_id       TEXT PRIMARY KEY,
            league_id      TEXT NOT NULL,
            start_time     TEXT NOT NULL,
            state          TEXT NOT NULL,
            team_a         TEXT NOT NULL,
            team_b         TEXT NOT NULL,
            best_of        INTEGER NOT NULL DEFAULT 3,
            last_refreshed TEXT NOT NULL
        )
    """)
    c.execute("CREATE INDEX IF NOT EXISTS idx_pro_schedule_window ON pro_schedule(start_time)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_pro_schedule_teams ON pro_schedule(team_a, team_b)")

    c.execute("""
        CREATE TABLE IF NOT EXISTS pro_standings (
            team_name      TEXT PRIMARY KEY,
            league_id      TEXT NOT NULL,
            tournament_id  TEXT,
            stage_name     TEXT,
            wins           INTEGER NOT NULL DEFAULT 0,
            losses         INTEGER NOT NULL DEFAULT 0,
            rank           INTEGER,
            last_refreshed TEXT NOT NULL
        )
    """)
    c.execute("CREATE INDEX IF NOT EXISTS idx_pro_standings_rank ON pro_standings(rank)")

    # Migration: draft_queue — add team_pick column, make player_id nullable
    dq_cols = [r[1] for r in c.execute("PRAGMA table_info(draft_queue)").fetchall()]
    if "team_pick" not in dq_cols:
        c.execute("ALTER TABLE draft_queue RENAME TO draft_queue_old")
        c.execute("""
            CREATE TABLE draft_queue (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                team_id   INTEGER NOT NULL REFERENCES fantasy_teams(id),
                player_id INTEGER REFERENCES players(id),
                team_pick TEXT,
                rank      INTEGER NOT NULL DEFAULT 0
            )
        """)
        c.execute(
            "INSERT INTO draft_queue (team_id, player_id, rank) "
            "SELECT team_id, player_id, rank FROM draft_queue_old"
        )
        c.execute("DROP TABLE draft_queue_old")

    # Migration: add email column to fantasy_teams
    ft_cols = [r[1] for r in c.execute("PRAGMA table_info(fantasy_teams)").fetchall()]
    if "email" not in ft_cols:
        c.execute("ALTER TABLE fantasy_teams ADD COLUMN email TEXT")

    # Migration: add image_url and region columns to players
    p_cols = [r[1] for r in c.execute("PRAGMA table_info(players)").fetchall()]
    if "image_url" not in p_cols:
        c.execute("ALTER TABLE players ADD COLUMN image_url TEXT")
    if "region" not in p_cols:
        c.execute("ALTER TABLE players ADD COLUMN region TEXT NOT NULL DEFAULT 'LCK'")

    # Migration: add opponent_name, series_game_number, champion to game_results
    gr_cols = [r[1] for r in c.execute("PRAGMA table_info(game_results)").fetchall()]
    if "opponent_name" not in gr_cols:
        c.execute("ALTER TABLE game_results ADD COLUMN opponent_name TEXT DEFAULT ''")
    if "series_game_number" not in gr_cols:
        c.execute("ALTER TABLE game_results ADD COLUMN series_game_number INTEGER DEFAULT 1")
    if "champion" not in gr_cols:
        c.execute("ALTER TABLE game_results ADD COLUMN champion TEXT DEFAULT ''")
    if "base_game_id" not in gr_cols:
        c.execute("ALTER TABLE game_results ADD COLUMN base_game_id TEXT DEFAULT ''")
        # Populate base_game_id for existing rows.
        # Player rows: game_id = '{base}_{player_name}'  → strip last _{player_name}
        c.execute("""
            UPDATE game_results
            SET base_game_id = substr(game_id, 1, length(game_id) - length(player_name) - 1)
            WHERE player_name != team_name AND game_id IS NOT NULL AND game_id != ''
        """)
        # Team rows: game_id = '{base}_TEAM_{team_name}' → strip last _TEAM_{team_name} (6 + len)
        c.execute("""
            UPDATE game_results
            SET base_game_id = substr(game_id, 1, length(game_id) - length(player_name) - 6)
            WHERE player_name = team_name AND game_id IS NOT NULL AND game_id != ''
        """)

    # Migration: trade_players — add team_pick, make player_id nullable
    tp_cols = [r[1] for r in c.execute("PRAGMA table_info(trade_players)").fetchall()]
    if "team_pick" not in tp_cols:
        c.execute("ALTER TABLE trade_players RENAME TO trade_players_old")
        c.execute("""
            CREATE TABLE trade_players (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                trade_id  INTEGER NOT NULL REFERENCES trades(id),
                player_id INTEGER REFERENCES players(id),
                team_pick TEXT,
                direction TEXT NOT NULL
            )
        """)
        c.execute(
            "INSERT INTO trade_players (id, trade_id, player_id, direction) "
            "SELECT id, trade_id, player_id, direction FROM trade_players_old"
        )
        c.execute("DROP TABLE trade_players_old")

    # Migration: waivers — add team_pick, make player_id nullable
    wv_cols = [r[1] for r in c.execute("PRAGMA table_info(waivers)").fetchall()]
    if "team_pick" not in wv_cols:
        c.execute("ALTER TABLE waivers RENAME TO waivers_old")
        c.execute("""
            CREATE TABLE waivers (
                id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                player_id          INTEGER REFERENCES players(id),
                team_pick          TEXT,
                dropped_by_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
                date_dropped       TEXT NOT NULL,
                expires_at         TEXT NOT NULL,
                status             TEXT NOT NULL DEFAULT 'pending'
            )
        """)
        c.execute(
            "INSERT INTO waivers (id, player_id, dropped_by_team_id, date_dropped, expires_at, status) "
            "SELECT id, player_id, dropped_by_team_id, date_dropped, expires_at, status FROM waivers_old"
        )
        c.execute("DROP TABLE waivers_old")

    # Migration: waiver_claims — add team_pick + drop_team_pick, make player_id nullable
    wc_cols = [r[1] for r in c.execute("PRAGMA table_info(waiver_claims)").fetchall()]
    if "team_pick" not in wc_cols:
        c.execute("ALTER TABLE waiver_claims RENAME TO waiver_claims_old")
        c.execute("""
            CREATE TABLE waiver_claims (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                player_id        INTEGER REFERENCES players(id),
                team_pick        TEXT,
                claiming_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
                target_slot      TEXT NOT NULL,
                drop_player_id   INTEGER REFERENCES players(id),
                drop_team_pick   TEXT,
                submitted_at     TEXT NOT NULL,
                status           TEXT NOT NULL DEFAULT 'pending'
            )
        """)
        c.execute(
            "INSERT INTO waiver_claims (id, player_id, claiming_team_id, target_slot, "
            "drop_player_id, submitted_at, status) "
            "SELECT id, player_id, claiming_team_id, target_slot, "
            "drop_player_id, submitted_at, status FROM waiver_claims_old"
        )
        c.execute("DROP TABLE waiver_claims_old")

    # Migration: matchups — add playoff columns
    m_cols = [r[1] for r in c.execute("PRAGMA table_info(matchups)").fetchall()]
    if "match_type" not in m_cols:
        c.execute("ALTER TABLE matchups ADD COLUMN match_type TEXT NOT NULL DEFAULT 'regular'")
    if "bracket" not in m_cols:
        c.execute("ALTER TABLE matchups ADD COLUMN bracket TEXT DEFAULT NULL")
    if "playoff_round" not in m_cols:
        c.execute("ALTER TABLE matchups ADD COLUMN playoff_round INTEGER DEFAULT NULL")

    # Migration: player_form — win/loss-split averages for projections
    pf_cols = [r[1] for r in c.execute("PRAGMA table_info(player_form)").fetchall()]
    if "avg_ppg_wins" not in pf_cols:
        c.execute("ALTER TABLE player_form ADD COLUMN avg_ppg_wins REAL NOT NULL DEFAULT 0.0")
    if "avg_ppg_losses" not in pf_cols:
        c.execute("ALTER TABLE player_form ADD COLUMN avg_ppg_losses REAL NOT NULL DEFAULT 0.0")

    # Migration: users — per-coach prediction blend weights
    u_cols = [r[1] for r in c.execute("PRAGMA table_info(users)").fetchall()]
    if "pred_weight_l3" not in u_cols:
        c.execute("ALTER TABLE users ADD COLUMN pred_weight_l3  REAL NOT NULL DEFAULT 0.5")
    if "pred_weight_avg" not in u_cols:
        c.execute("ALTER TABLE users ADD COLUMN pred_weight_avg REAL NOT NULL DEFAULT 0.3")
    if "pred_weight_vs_opp" not in u_cols:
        c.execute("ALTER TABLE users ADD COLUMN pred_weight_vs_opp REAL NOT NULL DEFAULT 0.2")

    conn.commit()
    conn.close()

