import sqlite3
import os

# Default DB file lives at the project root (parent of this package), not
# inside the package — preserves the pre-split path for local dev.
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("DATABASE_PATH") or os.path.join(_PROJECT_ROOT, "lol_fantasy.db")

# Canonical LoL roster order: Top, Jungle, Mid, ADC, Support, Flex, Team.
_SLOT_ORDER_CASE = (
    "CASE {col} WHEN 'Top' THEN 0 WHEN 'Jungle' THEN 1 WHEN 'Mid' THEN 2 "
    "WHEN 'ADC' THEN 3 WHEN 'Support' THEN 4 WHEN 'Flex' THEN 5 "
    "WHEN 'Team' THEN 6 ELSE 99 END"
)


def get_db():
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    # Enable WAL mode once at startup — persists in the DB file
    _setup = sqlite3.connect(DB_PATH, timeout=20)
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


# ── Fantasy Teams ─────────────────────────────────────────────────────────────

def get_all_fantasy_teams():
    conn = get_db()
    rows = conn.execute("SELECT * FROM fantasy_teams ORDER BY team_name").fetchall()
    conn.close()
    return rows


def get_fantasy_team(team_id):
    conn = get_db()
    row = conn.execute("SELECT * FROM fantasy_teams WHERE id = ?", (team_id,)).fetchone()
    conn.close()
    return row


def create_fantasy_team(owner_name, team_name):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO fantasy_teams (owner_name, team_name) VALUES (?, ?)",
            (owner_name, team_name),
        )
        conn.commit()
    finally:
        conn.close()


def delete_fantasy_team(team_id):
    """
    Delete a fantasy team. Raises ValueError if the team has any draft picks,
    matchups, or trades — those require manual cleanup first.
    """
    conn = get_db()
    try:
        checks = [
            ("draft_picks",   "fantasy_team_id"),
            ("matchups",      "home_team_id"),
            ("matchups",      "away_team_id"),
            ("trades",        "offering_team_id"),
            ("trades",        "receiving_team_id"),
        ]
        for table, col in checks:
            n = conn.execute(
                f"SELECT COUNT(*) AS n FROM {table} WHERE {col} = ?", (team_id,)
            ).fetchone()["n"]
            if n > 0:
                raise ValueError(
                    f"Cannot delete: team has rows in '{table}'. "
                    "Reset the draft and clear matchups first."
                )
        # Safe to delete — clean up peripheral tables
        for table, col in [
            ("waiver_priority",   "fantasy_team_id"),
            ("waiver_claims",     "claiming_team_id"),
            ("week_scores",       "fantasy_team_id"),
            ("power_rankings",    "fantasy_team_id"),
            ("notifications",     "fantasy_team_id"),
            ("fantasy_scores",    "fantasy_team_id"),
        ]:
            conn.execute(f"DELETE FROM {table} WHERE {col} = ?", (team_id,))
        conn.execute("DELETE FROM fantasy_teams WHERE id = ?", (team_id,))
        conn.commit()
    finally:
        conn.close()


# ── Players ───────────────────────────────────────────────────────────────────

def get_all_players():
    conn = get_db()
    rows = conn.execute("SELECT * FROM players ORDER BY role, player_name").fetchall()
    conn.close()
    return rows


def get_players_by_role(role):
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM players WHERE role = ? ORDER BY player_name", (role,)
    ).fetchall()
    conn.close()
    return rows


def get_players_with_stats(year=None):
    """
    Returns all players with aggregated season stats and their current fantasy team.
    Optionally filtered to a specific year (string e.g. '2025').
    Ordered by total fantasy points descending.
    """
    conn = get_db()
    rows = conn.execute(
        """
        SELECT
            p.id, p.player_name, p.team_name, p.role,
            COALESCE(p.image_url, '')  AS image_url,
            COALESCE(p.region, 'LCK') AS region,
            ft.team_name               AS fantasy_team_name,
            COUNT(gr.id)               AS games,
            COALESCE(ROUND(AVG(gr.kills),   1), 0) AS avg_kills,
            COALESCE(ROUND(AVG(gr.deaths),  1), 0) AS avg_deaths,
            COALESCE(ROUND(AVG(gr.assists), 1), 0) AS avg_assists,
            COALESCE(ROUND(AVG(gr.cs),      0), 0) AS avg_cs,
            COALESCE(ROUND(SUM(
                gr.kills * 3.0 + gr.deaths * -1.0 + gr.assists * 1.5 +
                (gr.cs / 10.0) * 0.5 + CASE WHEN gr.win THEN 2.0 ELSE 0.0 END
            ), 2), 0) AS total_pts,
            COALESCE(ROUND(AVG(
                gr.kills * 3.0 + gr.deaths * -1.0 + gr.assists * 1.5 +
                (gr.cs / 10.0) * 0.5 + CASE WHEN gr.win THEN 2.0 ELSE 0.0 END
            ), 2), 0) AS avg_pts,
            COALESCE(ROUND(AVG(CASE WHEN gr.win THEN 100.0 ELSE 0 END), 0), 0) AS win_pct
        FROM players p
        LEFT JOIN game_results gr
            ON  gr.player_name = p.player_name
            AND gr.player_name != gr.team_name
            AND (? IS NULL OR strftime('%Y', gr.date) = ?)
        LEFT JOIN draft_picks dp ON dp.player_id = p.id AND dp.slot != 'Team'
        LEFT JOIN fantasy_teams ft ON dp.fantasy_team_id = ft.id
        GROUP BY p.id
        ORDER BY total_pts DESC, p.team_name, p.role
        """,
        (year, year),
    ).fetchall()
    conn.close()
    return rows


def get_game_result_years():
    """Returns distinct years present in game_results, newest first."""
    conn = get_db()
    rows = conn.execute(
        "SELECT DISTINCT strftime('%Y', date) AS yr FROM game_results ORDER BY yr DESC"
    ).fetchall()
    conn.close()
    return [r["yr"] for r in rows if r["yr"]]


def upsert_player(player_name, team_name, role, image_url=None, region="LCK"):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO players (player_name, team_name, role, image_url, region)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(player_name) DO UPDATE SET
                team_name = excluded.team_name,
                role      = excluded.role,
                image_url = COALESCE(excluded.image_url, players.image_url),
                region    = excluded.region
            """,
            (player_name, team_name, role, image_url, region),
        )
        conn.commit()
    finally:
        conn.close()


# ── Draft Picks ───────────────────────────────────────────────────────────────

def get_roster(fantasy_team_id):
    conn = get_db()
    rows = conn.execute(
        f"""
        SELECT dp.slot, dp.player_id, dp.team_pick, p.player_name, p.team_name, p.role, p.image_url
        FROM draft_picks dp
        LEFT JOIN players p ON dp.player_id = p.id
        WHERE dp.fantasy_team_id = ?
        ORDER BY {_SLOT_ORDER_CASE.format(col='dp.slot')}
        """,
        (fantasy_team_id,),
    ).fetchall()
    conn.close()
    return rows


def set_draft_pick(fantasy_team_id, slot, player_id, team_pick=None):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO draft_picks (fantasy_team_id, slot, player_id, team_pick)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(fantasy_team_id, slot) DO UPDATE SET
                player_id = excluded.player_id,
                team_pick = excluded.team_pick
            """,
            (fantasy_team_id, slot, player_id, team_pick),
        )
        conn.commit()
    finally:
        conn.close()


def get_fantasy_team_by_name(team_name):
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM fantasy_teams WHERE team_name = ?", (team_name,)
    ).fetchone()
    conn.close()
    return row


def get_player_by_id(player_id):
    conn = get_db()
    row = conn.execute("SELECT * FROM players WHERE id = ?", (player_id,)).fetchone()
    conn.close()
    return row


def get_all_drafted_player_ids():
    """Return set of player_ids already in any draft_picks row."""
    conn = get_db()
    rows = conn.execute(
        "SELECT player_id FROM draft_picks WHERE player_id IS NOT NULL"
    ).fetchall()
    conn.close()
    return {r["player_id"] for r in rows}


def get_drafted_team_picks():
    """Return set of pro team names already chosen for a Team slot."""
    conn = get_db()
    rows = conn.execute(
        "SELECT team_pick FROM draft_picks WHERE team_pick IS NOT NULL"
    ).fetchall()
    conn.close()
    return {r["team_pick"] for r in rows}


def get_pro_team_names():
    """Return sorted list of unique pro team names from the players table."""
    conn = get_db()
    rows = conn.execute(
        "SELECT DISTINCT team_name FROM players ORDER BY team_name"
    ).fetchall()
    conn.close()
    return [r["team_name"] for r in rows]


def get_pro_team_stats():
    """
    Returns {team_name: {games, wins, losses, win_pct, barons, dragons, approx_pts}}
    from game_results team rows (player_name == team_name).
    approx_pts = wins*5 + barons + dragons (excludes sweep/perfect bonuses).
    """
    conn = get_db()
    rows = conn.execute(
        """
        SELECT team_name,
               COUNT(*)       AS games,
               SUM(win)       AS wins,
               COUNT(*) - SUM(win) AS losses,
               ROUND(AVG(CASE WHEN win THEN 100.0 ELSE 0 END), 0) AS win_pct,
               SUM(barons)    AS barons,
               SUM(dragons)   AS dragons,
               SUM(win)*5 + SUM(barons) + SUM(dragons) AS approx_pts
        FROM game_results
        WHERE player_name = team_name
        GROUP BY team_name
        """
    ).fetchall()
    conn.close()
    return {r["team_name"]: r for r in rows}


def get_pro_team_stats_for_range(start_date, end_date):
    """Same as get_pro_team_stats but filtered to a date range."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT team_name,
               COUNT(*)       AS games,
               SUM(win)       AS wins,
               COUNT(*) - SUM(win) AS losses,
               ROUND(AVG(CASE WHEN win THEN 100.0 ELSE 0 END), 0) AS win_pct,
               SUM(barons)    AS barons,
               SUM(dragons)   AS dragons,
               SUM(win)*5 + SUM(barons) + SUM(dragons) AS approx_pts
        FROM game_results
        WHERE player_name = team_name
          AND date BETWEEN ? AND ?
        GROUP BY team_name
        """,
        (start_date, end_date),
    ).fetchall()
    conn.close()
    return {r["team_name"]: r for r in rows}


def upsert_team_logo(team_name, logo_url):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO team_logos (team_name, logo_url) VALUES (?, ?) "
            "ON CONFLICT(team_name) DO UPDATE SET logo_url = excluded.logo_url",
            (team_name, logo_url),
        )
        conn.commit()
    finally:
        conn.close()


def get_all_team_logos():
    """Returns {team_name: logo_url} for all stored logos."""
    conn = get_db()
    rows = conn.execute("SELECT team_name, logo_url FROM team_logos").fetchall()
    conn.close()
    return {r["team_name"]: r["logo_url"] for r in rows}


# ── League Settings ───────────────────────────────────────────────────────────

_LEAGUE_SETTINGS_DEFAULTS = {
    # Player scoring
    "kill_pts":            "3.0",
    "death_pts":           "-1.0",
    "assist_pts":          "1.5",
    "cs_per_10_pts":       "0.5",
    "win_bonus_pts":       "2.0",
    # Team scoring
    "team_win_pts":        "5.0",
    "baron_pts":           "1.0",
    "dragon_pts":          "1.0",
    "clean_sweep_pts":     "3.0",
    "perfect_game_pts":    "5.0",
    # Roster lock (0=Mon … 6=Sun); lock Tue 22:00 UTC → Sun 22:00 UTC (= 11pm BST)
    "lock_day":            "1",
    "lock_hour_utc":       "22",
    "unlock_hour_utc":     "22",
    # Waiver window
    "waiver_window_hours": "24",
    # Season
    "season_start_date":   "",
    # Playoffs
    "playoffs_enabled":    "0",
    "playoff_start_week":  "",
    # Data source
    "csv_url":             "https://drive.google.com/uc?export=download&id=1hnpbrUpBMS1TZI7IovfpKeZfWJH1Aptm",
}


def get_league_settings() -> dict:
    """Returns all league settings merged with defaults."""
    conn = get_db()
    rows = conn.execute("SELECT key, value FROM league_settings").fetchall()
    conn.close()
    result = _LEAGUE_SETTINGS_DEFAULTS.copy()
    result.update({r["key"]: r["value"] for r in rows})
    return result


def set_league_settings(settings: dict):
    """Bulk-upsert league settings."""
    conn = get_db()
    for key, value in settings.items():
        conn.execute(
            "INSERT OR REPLACE INTO league_settings (key, value) VALUES (?, ?)",
            (key, str(value)),
        )
    conn.commit()
    conn.close()


def clear_draft_picks():
    conn = get_db()
    try:
        conn.execute("DELETE FROM draft_picks")
        conn.commit()
    finally:
        conn.close()


# ── Game Results ──────────────────────────────────────────────────────────────

def insert_game_result(date, player_name, team_name, kills, deaths, assists,
                        cs, win, first_blood, barons, dragons, game_id,
                        opponent_name="", series_game_number=1, champion="",
                        base_game_id=""):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT OR IGNORE INTO game_results
                (date, player_name, team_name, kills, deaths, assists,
                 cs, win, first_blood, barons, dragons, game_id,
                 opponent_name, series_game_number, champion, base_game_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (date, player_name, team_name, kills, deaths, assists,
             cs, win, first_blood, barons, dragons, game_id,
             opponent_name, series_game_number, champion, base_game_id),
        )
        inserted = conn.execute("SELECT changes()").fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    return inserted > 0


def get_results_for_date(date):
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM game_results WHERE date = ?", (date,)
    ).fetchall()
    conn.close()
    return rows


def has_results_for_date(date):
    conn = get_db()
    count = conn.execute(
        "SELECT COUNT(*) FROM game_results WHERE date = ?", (date,)
    ).fetchone()[0]
    conn.close()
    return count > 0


# ── Fantasy Scores ────────────────────────────────────────────────────────────

def upsert_fantasy_score(date, fantasy_team_id, player_name, slot, points):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO fantasy_scores (date, fantasy_team_id, player_name, slot, points)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT DO NOTHING
            """,
            (date, fantasy_team_id, player_name, slot, points),
        )
        conn.commit()
    finally:
        conn.close()


def get_scores_for_date(date):
    conn = get_db()
    rows = conn.execute(
        f"""
        SELECT fs.*, ft.team_name, ft.owner_name
        FROM fantasy_scores fs
        JOIN fantasy_teams ft ON fs.fantasy_team_id = ft.id
        WHERE fs.date = ?
        ORDER BY ft.team_name, {_SLOT_ORDER_CASE.format(col='fs.slot')}
        """,
        (date,),
    ).fetchall()
    conn.close()
    return rows


def get_standings():
    conn = get_db()
    rows = conn.execute(
        """
        SELECT ft.id, ft.team_name, ft.owner_name,
               ROUND(COALESCE(SUM(fs.points), 0), 2) AS total_points
        FROM fantasy_teams ft
        LEFT JOIN fantasy_scores fs ON ft.id = fs.fantasy_team_id
        GROUP BY ft.id
        ORDER BY total_points DESC
        """,
    ).fetchall()
    conn.close()
    return rows


def get_standings_with_weekly(week_start, week_end, season_start=None):
    """Returns standings with both weekly (Mon-Sun) and season totals.
    If season_start is given, total_points only counts scores on or after that date."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT ft.id, ft.team_name, ft.owner_name,
               ROUND(COALESCE(SUM(CASE WHEN fs.date BETWEEN ? AND ? THEN fs.points ELSE 0 END), 0), 2) AS week_points,
               ROUND(COALESCE(SUM(CASE WHEN (? IS NULL OR fs.date >= ?) THEN fs.points ELSE 0 END), 0), 2) AS total_points
        FROM fantasy_teams ft
        LEFT JOIN fantasy_scores fs ON ft.id = fs.fantasy_team_id
        GROUP BY ft.id
        ORDER BY total_points DESC
        """,
        (week_start, week_end, season_start, season_start),
    ).fetchall()
    conn.close()
    return rows


def get_standings_prev_week(prev_week_end, season_start=None):
    """Returns fantasy teams ordered by total_points accumulated up to prev_week_end.
    Used to compute week-over-week standings movement."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT ft.id,
               ROUND(COALESCE(SUM(
                   CASE WHEN (? IS NULL OR fs.date >= ?) AND fs.date <= ? THEN fs.points ELSE 0 END
               ), 0), 2) AS total_points
        FROM fantasy_teams ft
        LEFT JOIN fantasy_scores fs ON ft.id = fs.fantasy_team_id
        GROUP BY ft.id
        ORDER BY total_points DESC
        """,
        (season_start, season_start, prev_week_end),
    ).fetchall()
    conn.close()
    return rows


def get_games_played_this_week(week_start, week_end):
    """Returns {pro_team_name: game_count} for team-level rows in the current week."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT team_name, COUNT(DISTINCT base_game_id) AS cnt
        FROM game_results
        WHERE player_name = team_name
          AND date BETWEEN ? AND ?
        GROUP BY team_name
        """,
        (week_start, week_end),
    ).fetchall()
    conn.close()
    return {r["team_name"]: r["cnt"] for r in rows}


def get_player_week_stats(player_names, week_start, week_end):
    """Return summed game stats for a list of players over a date range.

    Returns {player_name: {kills, assists, deaths, cs, games}} for player rows only
    (excludes team-level rows where player_name == team_name).
    """
    if not player_names:
        return {}
    conn = get_db()
    placeholders = ",".join("?" * len(player_names))
    rows = conn.execute(
        f"""
        SELECT player_name,
               SUM(kills)   AS kills,
               SUM(assists) AS assists,
               SUM(deaths)  AS deaths,
               SUM(cs)      AS cs,
               COUNT(*)     AS games
        FROM game_results
        WHERE player_name IN ({placeholders})
          AND player_name != team_name
          AND date BETWEEN ? AND ?
        GROUP BY player_name
        """,
        (*player_names, week_start, week_end),
    ).fetchall()
    conn.close()
    return {r["player_name"]: dict(r) for r in rows}


def get_player_week_stats_per_game(player_names, team_names, week_start, week_end):
    """Per-game breakdown for stacked chart detail.

    Returns:
      players: {player_name: [{base_game_id, opponent_name, champion, kills, assists, deaths, cs, win, series_game_number}]}
      teams:   {team_name:   [{base_game_id, opponent_name, wins, barons, dragons}]}
    """
    players, teams = {}, {}
    if not player_names and not team_names:
        return players, teams
    conn = get_db()

    if player_names:
        ph = ",".join("?" * len(player_names))
        rows = conn.execute(
            f"""
            SELECT player_name, base_game_id, opponent_name, champion,
                   kills, assists, deaths, cs, win, series_game_number
            FROM game_results
            WHERE player_name IN ({ph})
              AND player_name != team_name
              AND date BETWEEN ? AND ?
            ORDER BY player_name, base_game_id
            """,
            (*player_names, week_start, week_end),
        ).fetchall()
        for r in rows:
            players.setdefault(r["player_name"], []).append(dict(r))

    if team_names:
        ph = ",".join("?" * len(team_names))
        rows = conn.execute(
            f"""
            SELECT team_name, base_game_id, opponent_name,
                   win AS wins, barons, dragons
            FROM game_results
            WHERE team_name IN ({ph})
              AND player_name = team_name
              AND date BETWEEN ? AND ?
            ORDER BY team_name, base_game_id
            """,
            (*team_names, week_start, week_end),
        ).fetchall()
        for r in rows:
            teams.setdefault(r["team_name"], []).append(dict(r))

    conn.close()
    return players, teams


def get_player_season_stat_avgs(player_names):
    """Per-game season averages for kills/assists/deaths/cs for a list of players."""
    if not player_names:
        return {}
    conn = get_db()
    placeholders = ",".join("?" * len(player_names))
    rows = conn.execute(
        f"""
        SELECT player_name,
               ROUND(AVG(kills),   2) AS kills_avg,
               ROUND(AVG(assists), 2) AS assists_avg,
               ROUND(AVG(deaths),  2) AS deaths_avg,
               ROUND(AVG(cs),      2) AS cs_avg
        FROM game_results
        WHERE player_name IN ({placeholders})
          AND player_name != team_name
        GROUP BY player_name
        """,
        player_names,
    ).fetchall()
    conn.close()
    return {r["player_name"]: dict(r) for r in rows}


def get_team_week_stats(team_names, week_start, week_end):
    """Summed wins/barons/dragons and game count for team-level rows over a date range."""
    if not team_names:
        return {}
    conn = get_db()
    placeholders = ",".join("?" * len(team_names))
    rows = conn.execute(
        f"""
        SELECT team_name,
               SUM(win)     AS wins,
               SUM(barons)  AS barons,
               SUM(dragons) AS dragons,
               COUNT(*)     AS games
        FROM game_results
        WHERE team_name IN ({placeholders})
          AND player_name = team_name
          AND date BETWEEN ? AND ?
        GROUP BY team_name
        """,
        (*team_names, week_start, week_end),
    ).fetchall()
    conn.close()
    return {r["team_name"]: dict(r) for r in rows}


def get_games_played_this_week_by_series(week_start, week_end):
    """Count games played per series this week.

    Returns {frozenset({team_a, team_b}): games_played}. Uses team-level rows (player_name = team_name)
    and counts distinct base_game_id per unordered team pair, so both halves of the pairing
    contribute to the same series count.
    """
    conn = get_db()
    rows = conn.execute(
        """
        SELECT base_game_id, team_name, opponent_name
        FROM game_results
        WHERE player_name = team_name
          AND date BETWEEN ? AND ?
          AND opponent_name != ''
        """,
        (week_start, week_end),
    ).fetchall()
    conn.close()
    # Deduplicate by base_game_id — each series game appears twice (once per team row)
    games_by_id = {r["base_game_id"]: frozenset([r["team_name"], r["opponent_name"]]) for r in rows}
    counts: dict[frozenset, int] = {}
    for pair in games_by_id.values():
        if len(pair) != 2:
            continue
        counts[pair] = counts.get(pair, 0) + 1
    return counts


def get_series_scores_this_week(week_start, week_end):
    """Per-series per-team wins played so far this week.

    Returns {frozenset({team_a, team_b}): {team_a: wins, team_b: wins}}.
    Each team row (player_name = team_name) carries that team's own win flag for
    that game, so we tally wins per team under the unordered pair key.
    """
    conn = get_db()
    rows = conn.execute(
        """
        SELECT team_name, opponent_name, win
        FROM game_results
        WHERE player_name = team_name
          AND date BETWEEN ? AND ?
          AND opponent_name != ''
        """,
        (week_start, week_end),
    ).fetchall()
    conn.close()
    scores: dict[frozenset, dict[str, int]] = {}
    for r in rows:
        team = r["team_name"]
        opp = r["opponent_name"]
        if not team or not opp:
            continue
        key = frozenset([team, opp])
        bucket = scores.setdefault(key, {team: 0, opp: 0})
        bucket.setdefault(team, 0)
        bucket.setdefault(opp, 0)
        if r["win"]:
            bucket[team] += 1
    return scores


def upsert_pro_schedule(match_id, league_id, start_time, state, team_a, team_b, best_of, last_refreshed):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO pro_schedule
                (match_id, league_id, start_time, state, team_a, team_b, best_of, last_refreshed)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(match_id) DO UPDATE SET
                league_id      = excluded.league_id,
                start_time     = excluded.start_time,
                state          = excluded.state,
                team_a         = excluded.team_a,
                team_b         = excluded.team_b,
                best_of        = excluded.best_of,
                last_refreshed = excluded.last_refreshed
            """,
            (match_id, league_id, start_time, state, team_a, team_b, best_of, last_refreshed),
        )
        conn.commit()
    finally:
        conn.close()


def get_pro_schedule_between(start_utc, end_utc):
    """Matches scheduled (or in-progress) within the window, ordered by start_time."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT * FROM pro_schedule
        WHERE start_time BETWEEN ? AND ?
        ORDER BY start_time
        """,
        (start_utc, end_utc),
    ).fetchall()
    conn.close()
    return rows


def get_pro_schedule_last_refresh():
    """Returns the latest last_refreshed value in pro_schedule, or None if empty."""
    conn = get_db()
    row = conn.execute("SELECT MAX(last_refreshed) AS t FROM pro_schedule").fetchone()
    conn.close()
    return row["t"] if row else None


def get_upcoming_pro_schedule(league_id, limit=30):
    """Non-completed series with start_time in the future, ordered soonest first."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT * FROM pro_schedule
        WHERE league_id = ?
          AND state != 'completed'
          AND start_time >= datetime('now')
        ORDER BY start_time
        LIMIT ?
        """,
        (league_id, limit),
    ).fetchall()
    conn.close()
    return rows


def get_recent_pro_schedule(league_id, limit=10):
    """Completed series, most recent first."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT * FROM pro_schedule
        WHERE league_id = ? AND state = 'completed'
        ORDER BY start_time DESC
        LIMIT ?
        """,
        (league_id, limit),
    ).fetchall()
    conn.close()
    return rows


def upsert_pro_standing(team_name, league_id, tournament_id, stage_name, wins, losses, rank, last_refreshed):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO pro_standings
                (team_name, league_id, tournament_id, stage_name, wins, losses, rank, last_refreshed)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(team_name) DO UPDATE SET
                league_id      = excluded.league_id,
                tournament_id  = excluded.tournament_id,
                stage_name     = excluded.stage_name,
                wins           = excluded.wins,
                losses         = excluded.losses,
                rank           = excluded.rank,
                last_refreshed = excluded.last_refreshed
            """,
            (team_name, league_id, tournament_id, stage_name, wins, losses, rank, last_refreshed),
        )
        conn.commit()
    finally:
        conn.close()


def get_pro_standings(league_id):
    """Returns per-team standings rows for a league, ranked ascending."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT * FROM pro_standings
        WHERE league_id = ?
        ORDER BY
          CASE WHEN rank IS NULL THEN 1 ELSE 0 END,
          rank ASC,
          wins DESC,
          losses ASC
        """,
        (league_id,),
    ).fetchall()
    conn.close()
    return rows


def get_last_updated():
    """Returns the most recent date in game_results, or None."""
    conn = get_db()
    row = conn.execute("SELECT MAX(date) AS last_date FROM game_results").fetchone()
    conn.close()
    return row["last_date"] if row else None


def get_team_scores_by_date(fantasy_team_id):
    """All fantasy score rows for a team, newest date first."""
    conn = get_db()
    rows = conn.execute(
        f"""
        SELECT date, slot, player_name, points
        FROM fantasy_scores
        WHERE fantasy_team_id = ?
        ORDER BY date DESC, {_SLOT_ORDER_CASE.format(col='slot')}
        """,
        (fantasy_team_id,),
    ).fetchall()
    conn.close()
    return rows


def get_player_by_name(player_name):
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM players WHERE player_name = ?", (player_name,)
    ).fetchone()
    conn.close()
    return row


def get_player_game_log(player_name, start_date=None, end_date=None):
    """
    All game_results rows for a player (excluding team rows), newest first.
    Optionally restricted to [start_date, end_date] (inclusive, YYYY-MM-DD).
    """
    conn = get_db()
    if start_date and end_date:
        rows = conn.execute(
            """
            SELECT * FROM game_results
            WHERE player_name = ? AND player_name != team_name
              AND date BETWEEN ? AND ?
            ORDER BY date DESC, game_id ASC
            """,
            (player_name, start_date, end_date),
        ).fetchall()
    else:
        rows = conn.execute(
            """
            SELECT * FROM game_results
            WHERE player_name = ? AND player_name != team_name
            ORDER BY date DESC, game_id ASC
            """,
            (player_name,),
        ).fetchall()
    conn.close()
    return rows


def get_pro_team_series(team_name):
    """
    Returns series history for a pro team grouped by (date, opponent_name),
    ordered most-recent first.

    Each entry: {date, opponent, games: [{game_number, win, barons, dragons}],
                 team_wins, opp_wins}
    """
    conn = get_db()
    rows = conn.execute(
        """
        SELECT date, opponent_name, series_game_number, win, barons, dragons, game_id
        FROM game_results
        WHERE team_name = ? AND player_name = team_name
          AND opponent_name IS NOT NULL AND opponent_name != ''
        ORDER BY date DESC, game_id ASC
        """,
        (team_name,),
    ).fetchall()
    conn.close()

    series = []
    idx_map = {}  # (date, opponent) → index in series list
    for r in rows:
        key = (r["date"], r["opponent_name"])
        if key not in idx_map:
            idx_map[key] = len(series)
            series.append({
                "date":      r["date"],
                "opponent":  r["opponent_name"],
                "games":     [],
                "team_wins": 0,
                "opp_wins":  0,
            })
        s = series[idx_map[key]]
        s["games"].append({
            "game_number": len(s["games"]) + 1,   # position in arrival order (already sorted by game_id ASC)
            "win":         bool(r["win"]),
            "barons":      r["barons"],
            "dragons":     r["dragons"],
        })
        if r["win"]:
            s["team_wins"] += 1
        else:
            s["opp_wins"] += 1
    return series


# ── Users ─────────────────────────────────────────────────────────────────────

def create_user(username, password_hash, is_admin=False, fantasy_team_id=None):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO users (username, password_hash, is_admin, fantasy_team_id)
            VALUES (?, ?, ?, ?)
            """,
            (username, password_hash, int(is_admin), fantasy_team_id),
        )
        conn.commit()
    finally:
        conn.close()


def get_user_count():
    conn = get_db()
    count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    conn.close()
    return count


def assign_user_team(user_id, fantasy_team_id):
    conn = get_db()
    try:
        conn.execute(
            "UPDATE users SET fantasy_team_id = ? WHERE id = ?",
            (fantasy_team_id, user_id),
        )
        conn.commit()
    finally:
        conn.close()


def get_user_by_username(username):
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM users WHERE username = ?", (username,)
    ).fetchone()
    conn.close()
    return row


def get_user_by_id(user_id):
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    conn.close()
    return row


def get_all_users():
    conn = get_db()
    rows = conn.execute(
        """
        SELECT u.*, ft.team_name
        FROM users u
        LEFT JOIN fantasy_teams ft ON u.fantasy_team_id = ft.id
        ORDER BY u.is_admin DESC, u.username
        """
    ).fetchall()
    conn.close()
    return rows


def delete_user(user_id):
    conn = get_db()
    try:
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()
    finally:
        conn.close()


def update_username(user_id, new_username):
    conn = get_db()
    try:
        conn.execute("UPDATE users SET username = ? WHERE id = ?", (new_username, user_id))
        conn.commit()
        return True, None
    except Exception as e:
        return False, str(e)
    finally:
        conn.close()


def update_password(user_id, new_password_hash):
    conn = get_db()
    try:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_password_hash, user_id))
        conn.commit()
    finally:
        conn.close()


def update_team_name(fantasy_team_id, new_name):
    conn = get_db()
    try:
        conn.execute("UPDATE fantasy_teams SET team_name = ? WHERE id = ?", (new_name, fantasy_team_id))
        conn.commit()
        return True, None
    except Exception as e:
        return False, str(e)
    finally:
        conn.close()


def update_user_team(user_id, fantasy_team_id):
    conn = get_db()
    try:
        conn.execute(
            "UPDATE users SET fantasy_team_id = ? WHERE id = ?",
            (fantasy_team_id, user_id),
        )
        conn.commit()
    finally:
        conn.close()


# ── Roster slot helpers ────────────────────────────────────────────────────────

def get_roster_slot_for_player(fantasy_team_id, player_id):
    """Returns the slot name for a player on a team, or None."""
    conn = get_db()
    row = conn.execute(
        "SELECT slot FROM draft_picks WHERE fantasy_team_id = ? AND player_id = ?",
        (fantasy_team_id, player_id),
    ).fetchone()
    conn.close()
    return row["slot"] if row else None


def null_roster_slot(fantasy_team_id, slot):
    """Set player_id = NULL (and team_pick = NULL for Team slot) for a slot."""
    conn = get_db()
    try:
        conn.execute(
            "UPDATE draft_picks SET player_id = NULL, team_pick = NULL WHERE fantasy_team_id = ? AND slot = ?",
            (fantasy_team_id, slot),
        )
        conn.commit()
    finally:
        conn.close()


def set_roster_slot_player(fantasy_team_id, slot, player_id):
    """Assign a player_id to a slot. Uses upsert to handle missing rows."""
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO draft_picks (fantasy_team_id, slot, player_id)
            VALUES (?, ?, ?)
            ON CONFLICT(fantasy_team_id, slot) DO UPDATE SET player_id = excluded.player_id
            """,
            (fantasy_team_id, slot, player_id),
        )
        conn.commit()
    finally:
        conn.close()


def get_roster_player_slots(fantasy_team_id):
    """Returns {slot: player_id} for all non-Team slots."""
    conn = get_db()
    rows = conn.execute(
        "SELECT slot, player_id FROM draft_picks WHERE fantasy_team_id = ? AND slot != 'Team'",
        (fantasy_team_id,),
    ).fetchall()
    conn.close()
    return {r["slot"]: r["player_id"] for r in rows}


# ── Waivers ───────────────────────────────────────────────────────────────────

def insert_waiver(player_id, dropped_by_team_id, date_dropped, expires_at, team_pick=None):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO waivers (player_id, team_pick, dropped_by_team_id, date_dropped, expires_at, status)
            VALUES (?, ?, ?, ?, ?, 'pending')
            """,
            (player_id, team_pick, dropped_by_team_id, date_dropped, expires_at),
        )
        conn.commit()
    finally:
        conn.close()


def get_active_waivers():
    """All pending waivers (players and team picks) with dropping team info, soonest expiry first."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT w.id, w.player_id, w.team_pick, w.expires_at,
               p.player_name, p.team_name AS pro_team, p.role,
               ft.team_name AS dropped_by_team_name, ft.id AS dropped_by_team_id
        FROM waivers w
        LEFT JOIN players p  ON w.player_id = p.id
        JOIN fantasy_teams ft ON w.dropped_by_team_id = ft.id
        WHERE w.status = 'pending'
        ORDER BY w.expires_at ASC
        """
    ).fetchall()
    conn.close()
    return rows


def get_expired_pending_waivers():
    """Waivers whose 24-hour period has passed but haven't been cleared yet."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    conn = get_db()
    rows = conn.execute(
        """
        SELECT w.id as waiver_id, w.player_id, w.team_pick,
               p.player_name, p.role,
               COALESCE(p.player_name, w.team_pick) AS display_name
        FROM waivers w
        LEFT JOIN players p ON w.player_id = p.id
        WHERE w.status = 'pending' AND w.expires_at <= ?
        """,
        (now,),
    ).fetchall()
    conn.close()
    return rows


def get_all_pending_waivers():
    """All pending waivers regardless of expiry (for admin force-process)."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT w.id as waiver_id, w.player_id, w.team_pick,
               p.player_name, p.role,
               COALESCE(p.player_name, w.team_pick) AS display_name
        FROM waivers w
        LEFT JOIN players p ON w.player_id = p.id
        WHERE w.status = 'pending'
        ORDER BY w.expires_at ASC
        """
    ).fetchall()
    conn.close()
    return rows


def update_waiver_status(waiver_id, status):
    conn = get_db()
    try:
        conn.execute("UPDATE waivers SET status = ? WHERE id = ?", (status, waiver_id))
        conn.commit()
    finally:
        conn.close()


def get_free_agents():
    """Players not on any roster and not on active waivers."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT p.*
        FROM players p
        WHERE p.id NOT IN (
            SELECT player_id FROM draft_picks WHERE player_id IS NOT NULL
        )
        AND p.id NOT IN (
            SELECT player_id FROM waivers WHERE status = 'pending'
        )
        ORDER BY p.role, p.player_name
        """
    ).fetchall()
    conn.close()
    return rows


def is_player_on_active_waiver(player_id):
    conn = get_db()
    row = conn.execute(
        "SELECT id FROM waivers WHERE player_id = ? AND status = 'pending'",
        (player_id,),
    ).fetchone()
    conn.close()
    return row is not None


# ── Waiver Claims ─────────────────────────────────────────────────────────────

def insert_waiver_claim(player_id, claiming_team_id, target_slot, drop_player_id, submitted_at,
                        team_pick=None, drop_team_pick=None, status='pending'):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO waiver_claims
                (player_id, team_pick, claiming_team_id, target_slot, drop_player_id,
                 drop_team_pick, submitted_at, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (player_id, team_pick, claiming_team_id, target_slot, drop_player_id,
             drop_team_pick, submitted_at, status),
        )
        conn.commit()
    finally:
        conn.close()


def has_pending_claim(claiming_team_id, player_id):
    conn = get_db()
    row = conn.execute(
        "SELECT id FROM waiver_claims WHERE claiming_team_id = ? AND player_id = ? AND status = 'pending'",
        (claiming_team_id, player_id),
    ).fetchone()
    conn.close()
    return row is not None


def has_pending_team_claim(claiming_team_id, team_pick):
    conn = get_db()
    row = conn.execute(
        "SELECT id FROM waiver_claims WHERE claiming_team_id = ? AND team_pick = ? AND status = 'pending'",
        (claiming_team_id, team_pick),
    ).fetchone()
    conn.close()
    return row is not None


def is_team_pick_on_active_waiver(team_pick):
    conn = get_db()
    row = conn.execute(
        "SELECT id FROM waivers WHERE team_pick = ? AND status = 'pending'",
        (team_pick,),
    ).fetchone()
    conn.close()
    return row is not None


def get_pending_claims_for_team(team_id):
    """Team's pending claims with player/team info."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT wc.id, wc.player_id, wc.team_pick, wc.target_slot, wc.drop_player_id,
               wc.drop_team_pick, wc.submitted_at,
               p.player_name, p.team_name AS pro_team, p.role,
               dp.player_name AS drop_player_name,
               COALESCE(p.player_name, wc.team_pick)       AS display_name,
               COALESCE(dp.player_name, wc.drop_team_pick) AS drop_display_name
        FROM waiver_claims wc
        LEFT JOIN players p  ON wc.player_id     = p.id
        LEFT JOIN players dp ON wc.drop_player_id = dp.id
        WHERE wc.claiming_team_id = ? AND wc.status = 'pending'
        ORDER BY wc.submitted_at ASC
        """,
        (team_id,),
    ).fetchall()
    conn.close()
    return rows


def delete_waiver_claim(claim_id):
    conn = get_db()
    try:
        conn.execute("DELETE FROM waiver_claims WHERE id = ?", (claim_id,))
        conn.commit()
    finally:
        conn.close()


def get_claim_by_id(claim_id):
    conn = get_db()
    row = conn.execute("SELECT * FROM waiver_claims WHERE id = ?", (claim_id,)).fetchone()
    conn.close()
    return row


# ── Team slot helpers ─────────────────────────────────────────────────────────

def get_roster_team_slot(fantasy_team_id):
    """Returns the pro team name in the Team slot, or None."""
    conn = get_db()
    row = conn.execute(
        "SELECT team_pick FROM draft_picks WHERE fantasy_team_id = ? AND slot = 'Team'",
        (fantasy_team_id,),
    ).fetchone()
    conn.close()
    return row["team_pick"] if row else None


def set_roster_slot_team_pick(fantasy_team_id, team_pick):
    """Upsert the Team slot with a pro team name (clears player_id)."""
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO draft_picks (fantasy_team_id, slot, team_pick, player_id)
            VALUES (?, 'Team', ?, NULL)
            ON CONFLICT(fantasy_team_id, slot) DO UPDATE SET
                team_pick = excluded.team_pick, player_id = NULL
            """,
            (fantasy_team_id, team_pick),
        )
        conn.commit()
    finally:
        conn.close()


def get_free_pro_teams():
    """Pro team names not on any roster and not on active waivers."""
    conn = get_db()
    drafted = {r[0] for r in conn.execute(
        "SELECT team_pick FROM draft_picks WHERE team_pick IS NOT NULL"
    ).fetchall()}
    on_waiver = {r[0] for r in conn.execute(
        "SELECT team_pick FROM waivers WHERE team_pick IS NOT NULL AND status = 'pending'"
    ).fetchall()}
    all_teams = [r[0] for r in conn.execute(
        "SELECT DISTINCT team_name FROM players ORDER BY team_name"
    ).fetchall()]
    conn.close()
    return [t for t in all_teams if t not in drafted and t not in on_waiver]


# ── Waiver / Transaction History ─────────────────────────────────────────────

def get_roster_acquisition_types(team_id):
    """
    Returns a dict mapping each current roster member to how they were acquired.
    Keys: player_id (int) for player slots, ("team", pick_name) for Team slot.
    Values: 'draft' | 'waiver' | 'trade'

    Priority: trade > draft_state check > waiver_claims > default 'waiver'
    draft_state.json is the ground truth for original picks — anyone currently
    on a roster who was not in those picks for this team was picked up post-draft.
    """
    import json, os

    # Load original draft picks from draft_state.json
    originally_drafted_names = set()  # player names originally drafted by this team
    draft_state_path = os.path.join(os.path.dirname(__file__), "draft_state.json")
    if os.path.exists(draft_state_path):
        try:
            with open(draft_state_path) as f:
                ds = json.load(f)
            for p in ds.get("picks", []):
                if p.get("team_id") == team_id:
                    originally_drafted_names.add(p["player"])
        except Exception:
            pass

    conn = get_db()

    # Players received via completed trades
    trade_rows = conn.execute(
        """
        SELECT tp.player_id, tp.team_pick
        FROM trades t
        JOIN trade_players tp ON tp.trade_id = t.id
        WHERE t.status = 'accepted'
          AND (
            (t.receiving_team_id = ? AND tp.direction = 'offered') OR
            (t.offering_team_id  = ? AND tp.direction = 'requested')
          )
        """,
        (team_id, team_id),
    ).fetchall()
    conn.close()
    trade_player_ids = {r["player_id"] for r in trade_rows if r["player_id"]}
    trade_team_picks = {r["team_pick"] for r in trade_rows if r["team_pick"]}

    roster = get_roster(team_id)
    result = {}
    for row in roster:
        pid   = row["player_id"]
        pname = row["player_name"]
        pick  = row["team_pick"]
        if pid:
            if pid in trade_player_ids:
                result[pid] = "trade"
            elif pname in originally_drafted_names:
                result[pid] = "draft"
            else:
                result[pid] = "waiver"
        if pick:
            if pick in trade_team_picks:
                result[("team", pick)] = "trade"
            elif pick in originally_drafted_names:
                result[("team", pick)] = "draft"
            else:
                result[("team", pick)] = "waiver"
    return result


def get_transaction_history(team_id=None, limit=60):
    """
    Returns unified list of drops and successful pickups, newest first.
    If team_id is given, filters to that team's activity only.
    Each row: event_type ('drop'|'pickup'), event_date, team_name, owner_name,
              player_name, role, related_player_name (dropped/given up player).
    """
    conn = get_db()
    params = []

    drop_filter = ""
    if team_id:
        drop_filter = "AND w.dropped_by_team_id = ?"
        params.append(team_id)

    pickup_filter = ""
    if team_id:
        pickup_filter = "AND wc.claiming_team_id = ?"
        params.append(team_id)

    params.append(limit)

    sql = f"""
        SELECT
            'drop'         AS event_type,
            w.date_dropped AS event_date,
            ft.team_name,
            ft.owner_name,
            COALESCE(p.player_name, w.team_pick) AS player_name,
            COALESCE(p.role, 'Team')             AS role,
            NULL                                 AS related_player_name
        FROM waivers w
        LEFT JOIN players p   ON w.player_id          = p.id
        JOIN fantasy_teams ft ON w.dropped_by_team_id = ft.id
        WHERE 1=1 {drop_filter}

        UNION ALL

        SELECT
            'pickup'        AS event_type,
            wc.submitted_at AS event_date,
            ft.team_name,
            ft.owner_name,
            COALESCE(p.player_name, wc.team_pick)       AS player_name,
            COALESCE(p.role, 'Team')                    AS role,
            COALESCE(dp.player_name, wc.drop_team_pick) AS related_player_name
        FROM waiver_claims wc
        LEFT JOIN players p   ON wc.player_id        = p.id
        JOIN fantasy_teams ft ON wc.claiming_team_id = ft.id
        LEFT JOIN players dp  ON wc.drop_player_id   = dp.id
        WHERE wc.status = 'successful' {pickup_filter}

        ORDER BY event_date DESC
        LIMIT ?
    """
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return rows


# ── Waiver Priority ───────────────────────────────────────────────────────────

def get_waiver_priority():
    """Returns teams ordered by priority rank (rank 1 = highest priority)."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT wp.priority_rank, ft.id, ft.team_name, ft.owner_name
        FROM waiver_priority wp
        JOIN fantasy_teams ft ON wp.fantasy_team_id = ft.id
        ORDER BY wp.priority_rank ASC
        """
    ).fetchall()
    conn.close()
    return rows


def upsert_waiver_priority(fantasy_team_id, priority_rank):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO waiver_priority (fantasy_team_id, priority_rank) VALUES (?, ?)
            ON CONFLICT(fantasy_team_id) DO UPDATE SET priority_rank = excluded.priority_rank
            """,
            (fantasy_team_id, priority_rank),
        )
        conn.commit()
    finally:
        conn.close()


def get_max_priority_rank():
    conn = get_db()
    row = conn.execute("SELECT MAX(priority_rank) AS mx FROM waiver_priority").fetchone()
    conn.close()
    return row["mx"] or 0


# ── Matchups ──────────────────────────────────────────────────────────────────

def insert_matchup(week_number, home_team_id, away_team_id):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO matchups (week_number, home_team_id, away_team_id) VALUES (?, ?, ?)",
            (week_number, home_team_id, away_team_id),
        )
        conn.commit()
    finally:
        conn.close()


def get_all_matchups():
    """Regular-season matchups joined with team names, ordered by week then id."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT m.*,
               ht.team_name AS home_team_name, ht.owner_name AS home_owner,
               at.team_name AS away_team_name, at.owner_name AS away_owner,
               wt.team_name AS winner_team_name
        FROM matchups m
        JOIN fantasy_teams ht ON m.home_team_id = ht.id
        JOIN fantasy_teams at ON m.away_team_id = at.id
        LEFT JOIN fantasy_teams wt ON m.winner_team_id = wt.id
        WHERE m.match_type = 'regular'
        ORDER BY m.week_number, m.id
        """
    ).fetchall()
    conn.close()
    return rows


def get_matchup_by_id(matchup_id):
    conn = get_db()
    row = conn.execute(
        """
        SELECT m.*,
               ht.team_name AS home_team_name, ht.owner_name AS home_owner,
               at.team_name AS away_team_name, at.owner_name AS away_owner,
               wt.team_name AS winner_team_name
        FROM matchups m
        JOIN fantasy_teams ht ON m.home_team_id = ht.id
        JOIN fantasy_teams at ON m.away_team_id = at.id
        LEFT JOIN fantasy_teams wt ON m.winner_team_id = wt.id
        WHERE m.id = ?
        """,
        (matchup_id,),
    ).fetchone()
    conn.close()
    return row


def get_matchups_for_week(week_number):
    """Regular-season matchups for a specific week."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT m.*,
               ht.team_name AS home_team_name,
               at.team_name AS away_team_name,
               wt.team_name AS winner_team_name
        FROM matchups m
        JOIN fantasy_teams ht ON m.home_team_id = ht.id
        JOIN fantasy_teams at ON m.away_team_id = at.id
        LEFT JOIN fantasy_teams wt ON m.winner_team_id = wt.id
        WHERE m.week_number = ? AND m.match_type = 'regular'
        ORDER BY m.id
        """,
        (week_number,),
    ).fetchall()
    conn.close()
    return rows


def finalize_matchup(matchup_id, home_points, away_points, winner_team_id):
    conn = get_db()
    try:
        conn.execute(
            """
            UPDATE matchups
            SET home_points = ?, away_points = ?, winner_team_id = ?, status = 'completed'
            WHERE id = ?
            """,
            (home_points, away_points, winner_team_id, matchup_id),
        )
        conn.commit()
    finally:
        conn.close()


def get_team_record(team_id):
    """Returns {wins, losses, draws} from completed regular-season matchups only."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT home_team_id, away_team_id, winner_team_id
        FROM matchups
        WHERE status = 'completed'
          AND match_type = 'regular'
          AND (home_team_id = ? OR away_team_id = ?)
        """,
        (team_id, team_id),
    ).fetchall()
    conn.close()
    wins = losses = draws = 0
    for r in rows:
        if r["winner_team_id"] is None:
            draws += 1
        elif r["winner_team_id"] == team_id:
            wins += 1
        else:
            losses += 1
    return {"wins": wins, "losses": losses, "draws": draws}


def get_h2h_record(team_a_id, team_b_id):
    """Returns H2H stats between two teams across completed regular-season matchups."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT home_team_id, away_team_id, home_points, away_points, winner_team_id
        FROM matchups
        WHERE status = 'completed'
          AND match_type = 'regular'
          AND ((home_team_id = ? AND away_team_id = ?)
            OR (home_team_id = ? AND away_team_id = ?))
        """,
        (team_a_id, team_b_id, team_b_id, team_a_id),
    ).fetchall()
    conn.close()
    wins_a = wins_b = 0
    pts_a = pts_b = 0.0
    for r in rows:
        if r["winner_team_id"] == team_a_id:
            wins_a += 1
        elif r["winner_team_id"] == team_b_id:
            wins_b += 1
        if r["home_team_id"] == team_a_id:
            pts_a += r["home_points"] or 0
            pts_b += r["away_points"] or 0
        else:
            pts_b += r["home_points"] or 0
            pts_a += r["away_points"] or 0
    return {
        "wins_a": wins_a, "wins_b": wins_b,
        "pts_a": round(pts_a, 2), "pts_b": round(pts_b, 2),
        "games": len(rows),
    }


def has_schedule():
    """Returns True if any matchups have been generated."""
    conn = get_db()
    count = conn.execute("SELECT COUNT(*) FROM matchups").fetchone()[0]
    conn.close()
    return count > 0


def get_schedule_week_offset():
    """
    Returns the ISO week number of the first scheduled regular-season matchup.
    Used to display 'Week 1, 2, 3...' instead of raw ISO week numbers.
    """
    conn = get_db()
    row = conn.execute(
        "SELECT MIN(week_number) AS min_w FROM matchups WHERE match_type = 'regular'"
    ).fetchone()
    conn.close()
    return row["min_w"] or 1


# ── Playoff helpers ───────────────────────────────────────────────────────────

def insert_playoff_matchup(week_number, home_team_id, away_team_id, bracket, playoff_round):
    """Insert one playoff matchup row. Returns the new row id."""
    conn = get_db()
    try:
        cursor = conn.execute(
            """INSERT INTO matchups
               (week_number, home_team_id, away_team_id, status, match_type, bracket, playoff_round)
               VALUES (?, ?, ?, 'scheduled', 'playoff', ?, ?)""",
            (week_number, home_team_id, away_team_id, bracket, playoff_round),
        )
        matchup_id = cursor.lastrowid
        conn.commit()
    finally:
        conn.close()
    return matchup_id


def get_playoff_matchups():
    """All playoff matchups joined with team names, ordered by bracket / round / id."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT m.*,
               ht.team_name AS home_team_name,
               at.team_name AS away_team_name,
               wt.team_name AS winner_team_name
        FROM matchups m
        LEFT JOIN fantasy_teams ht ON m.home_team_id = ht.id
        LEFT JOIN fantasy_teams at ON m.away_team_id = at.id
        LEFT JOIN fantasy_teams wt ON m.winner_team_id = wt.id
        WHERE m.match_type = 'playoff'
        ORDER BY m.bracket DESC, m.playoff_round, m.id
        """
    ).fetchall()
    conn.close()
    return rows


def get_playoff_matchups_for_round(bracket, playoff_round):
    """Playoff matchups for a specific bracket + round, ordered by id."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT m.*,
               ht.team_name AS home_team_name,
               at.team_name AS away_team_name,
               wt.team_name AS winner_team_name
        FROM matchups m
        LEFT JOIN fantasy_teams ht ON m.home_team_id = ht.id
        LEFT JOIN fantasy_teams at ON m.away_team_id = at.id
        LEFT JOIN fantasy_teams wt ON m.winner_team_id = wt.id
        WHERE m.match_type = 'playoff' AND m.bracket = ? AND m.playoff_round = ?
        ORDER BY m.id
        """,
        (bracket, playoff_round),
    ).fetchall()
    conn.close()
    return rows


def get_playoff_matchups_for_week(week_number):
    """All playoff matchups for a specific week number."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT m.*,
               ht.team_name AS home_team_name,
               at.team_name AS away_team_name,
               wt.team_name AS winner_team_name
        FROM matchups m
        LEFT JOIN fantasy_teams ht ON m.home_team_id = ht.id
        LEFT JOIN fantasy_teams at ON m.away_team_id = at.id
        LEFT JOIN fantasy_teams wt ON m.winner_team_id = wt.id
        WHERE m.match_type = 'playoff' AND m.week_number = ?
        ORDER BY m.id
        """,
        (week_number,),
    ).fetchall()
    conn.close()
    return rows


def update_playoff_matchup_teams(matchup_id, home_team_id, away_team_id):
    conn = get_db()
    try:
        conn.execute(
            "UPDATE matchups SET home_team_id = ?, away_team_id = ? WHERE id = ?",
            (home_team_id, away_team_id, matchup_id),
        )
        conn.commit()
    finally:
        conn.close()


def delete_all_playoff_matchups():
    conn = get_db()
    try:
        conn.execute("DELETE FROM matchups WHERE match_type = 'playoff'")
        conn.commit()
    finally:
        conn.close()


def count_completed_playoff_matchups():
    conn = get_db()
    count = conn.execute(
        "SELECT COUNT(*) FROM matchups WHERE match_type = 'playoff' AND status = 'completed'"
    ).fetchone()[0]
    conn.close()
    return count


# ── Week Scores ───────────────────────────────────────────────────────────────

def upsert_week_score(week_number, fantasy_team_id, total_points):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO week_scores (week_number, fantasy_team_id, total_points) VALUES (?, ?, ?)
            ON CONFLICT(week_number, fantasy_team_id) DO UPDATE SET total_points = excluded.total_points
            """,
            (week_number, fantasy_team_id, total_points),
        )
        conn.commit()
    finally:
        conn.close()


def get_week_scores(week_number):
    """Returns {fantasy_team_id: total_points} for the given week."""
    conn = get_db()
    rows = conn.execute(
        "SELECT fantasy_team_id, total_points FROM week_scores WHERE week_number = ?",
        (week_number,),
    ).fetchall()
    conn.close()
    return {r["fantasy_team_id"]: r["total_points"] for r in rows}


def get_all_week_scores_for_team(team_id):
    """All week_scores rows for a team, ordered by week_number."""
    conn = get_db()
    rows = conn.execute(
        "SELECT week_number, total_points FROM week_scores WHERE fantasy_team_id = ? ORDER BY week_number",
        (team_id,),
    ).fetchall()
    conn.close()
    return rows


def get_distinct_schedule_weeks():
    """All distinct week_numbers that have matchups, ordered ascending."""
    conn = get_db()
    rows = conn.execute(
        "SELECT DISTINCT week_number FROM matchups ORDER BY week_number"
    ).fetchall()
    conn.close()
    return [r["week_number"] for r in rows]


# ── Power Rankings ─────────────────────────────────────────────────────────────

def upsert_power_ranking(week_number, fantasy_team_id, rank, weighted_score,
                          previous_rank, blurb, calculated_at):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO power_rankings
                (week_number, fantasy_team_id, rank, weighted_score, previous_rank, blurb, calculated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(week_number, fantasy_team_id) DO UPDATE SET
                rank           = excluded.rank,
                weighted_score = excluded.weighted_score,
                previous_rank  = excluded.previous_rank,
                blurb          = excluded.blurb,
                calculated_at  = excluded.calculated_at
            """,
            (week_number, fantasy_team_id, rank, weighted_score, previous_rank, blurb, calculated_at),
        )
        conn.commit()
    finally:
        conn.close()


def get_power_rankings(week_number):
    """Power rankings for a week ordered by rank ASC, with team names."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT pr.*, ft.team_name, ft.owner_name
        FROM power_rankings pr
        JOIN fantasy_teams ft ON pr.fantasy_team_id = ft.id
        WHERE pr.week_number = ?
        ORDER BY pr.rank ASC
        """,
        (week_number,),
    ).fetchall()
    conn.close()
    return rows


def get_distinct_ranked_weeks():
    """All week_numbers that have power rankings, newest first."""
    conn = get_db()
    rows = conn.execute(
        "SELECT DISTINCT week_number FROM power_rankings ORDER BY week_number DESC"
    ).fetchall()
    conn.close()
    return [r["week_number"] for r in rows]


# ── Trades ────────────────────────────────────────────────────────────────────

def insert_trade(offering_team_id, receiving_team_id, offered_at):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO trades (offering_team_id, receiving_team_id, offered_at) VALUES (?, ?, ?)",
            (offering_team_id, receiving_team_id, offered_at),
        )
        trade_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.commit()
    finally:
        conn.close()
    return trade_id


def insert_trade_player(trade_id, player_id, direction, team_pick=None):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO trade_players (trade_id, player_id, team_pick, direction) VALUES (?, ?, ?, ?)",
            (trade_id, player_id, team_pick, direction),
        )
        conn.commit()
    finally:
        conn.close()


def get_trade_by_id(trade_id):
    conn = get_db()
    row = conn.execute(
        """
        SELECT t.*,
               ot.team_name AS offering_team_name, ot.owner_name AS offering_owner,
               rt.team_name AS receiving_team_name, rt.owner_name AS receiving_owner
        FROM trades t
        JOIN fantasy_teams ot ON t.offering_team_id = ot.id
        JOIN fantasy_teams rt ON t.receiving_team_id = rt.id
        WHERE t.id = ?
        """,
        (trade_id,),
    ).fetchone()
    conn.close()
    return row


def get_trade_players(trade_id):
    """Items (players or team picks) in a trade with direction and display info."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT tp.direction, tp.team_pick,
               p.id AS player_id, p.player_name, p.team_name AS pro_team,
               COALESCE(p.player_name, tp.team_pick) AS display_name,
               COALESCE(p.role, 'Team')              AS role
        FROM trade_players tp
        LEFT JOIN players p ON tp.player_id = p.id
        WHERE tp.trade_id = ?
        ORDER BY tp.direction, display_name
        """,
        (trade_id,),
    ).fetchall()
    conn.close()
    return rows


def update_trade_status(trade_id, status, resolved_at=None):
    conn = get_db()
    try:
        conn.execute(
            "UPDATE trades SET status = ?, resolved_at = ? WHERE id = ?",
            (status, resolved_at, trade_id),
        )
        conn.commit()
    finally:
        conn.close()


def insert_trade_vote(trade_id, voting_team_id, vote):
    conn = get_db()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO trade_votes (trade_id, voting_team_id, vote) VALUES (?, ?, ?)",
            (trade_id, voting_team_id, vote),
        )
        conn.commit()
    finally:
        conn.close()


def get_trade_votes(trade_id):
    conn = get_db()
    rows = conn.execute(
        """
        SELECT tv.vote, ft.team_name, ft.id AS team_id
        FROM trade_votes tv
        JOIN fantasy_teams ft ON tv.voting_team_id = ft.id
        WHERE tv.trade_id = ?
        """,
        (trade_id,),
    ).fetchall()
    conn.close()
    return rows


def has_voted(trade_id, team_id):
    conn = get_db()
    row = conn.execute(
        "SELECT id FROM trade_votes WHERE trade_id = ? AND voting_team_id = ?",
        (trade_id, team_id),
    ).fetchone()
    conn.close()
    return row is not None


def get_all_trades():
    """Summary of all trades ordered by newest first."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT t.*,
               ot.team_name AS offering_team_name,
               rt.team_name AS receiving_team_name
        FROM trades t
        JOIN fantasy_teams ot ON t.offering_team_id = ot.id
        JOIN fantasy_teams rt ON t.receiving_team_id = rt.id
        ORDER BY t.offered_at DESC
        """
    ).fetchall()
    conn.close()
    return rows


def get_accepted_trades_past_veto_window():
    """Trades accepted >24 hours ago still in 'accepted' status."""
    from datetime import datetime, timedelta, timezone
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM trades WHERE status = 'accepted' AND resolved_at <= ?",
        (cutoff,),
    ).fetchall()
    conn.close()
    return rows


def get_players_on_roster(team_id):
    """Player rows currently on a team (non-null player slots)."""
    conn = get_db()
    rows = conn.execute(
        f"""
        SELECT dp.slot, dp.player_id, p.player_name, p.role, p.team_name AS pro_team
        FROM draft_picks dp
        JOIN players p ON dp.player_id = p.id
        WHERE dp.fantasy_team_id = ? AND dp.player_id IS NOT NULL AND dp.slot != 'Team'
        ORDER BY {_SLOT_ORDER_CASE.format(col='dp.slot')}
        """,
        (team_id,),
    ).fetchall()
    conn.close()
    return rows


# ── Player Form ───────────────────────────────────────────────────────────────

def upsert_player_form(
    player_name, season_avg, last_3_avg, form_indicator, last_updated,
    avg_ppg_wins=0.0, avg_ppg_losses=0.0,
):
    conn = get_db()
    try:
        conn.execute(
            """
            INSERT INTO player_form (
                player_name, season_avg, last_3_avg, form_indicator, last_updated,
                avg_ppg_wins, avg_ppg_losses
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(player_name) DO UPDATE SET
                season_avg     = excluded.season_avg,
                last_3_avg     = excluded.last_3_avg,
                form_indicator = excluded.form_indicator,
                last_updated   = excluded.last_updated,
                avg_ppg_wins   = excluded.avg_ppg_wins,
                avg_ppg_losses = excluded.avg_ppg_losses
            """,
            (
                player_name, season_avg, last_3_avg, form_indicator, last_updated,
                avg_ppg_wins, avg_ppg_losses,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def get_player_form(player_name):
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM player_form WHERE player_name = ?", (player_name,)
    ).fetchone()
    conn.close()
    return row


def get_all_player_form():
    """Returns {player_name: row} dict for bulk lookups."""
    conn = get_db()
    rows = conn.execute("SELECT * FROM player_form").fetchall()
    conn.close()
    return {r["player_name"]: r for r in rows}


def get_player_vs_opponent_avg(player_name, opponent_name):
    """Average fantasy points for player in games where their pro team faced opponent_name."""
    if not player_name or not opponent_name:
        return None
    conn = get_db()
    row = conn.execute(
        """SELECT ROUND(AVG(fs.points), 2) AS avg_pts
           FROM fantasy_scores fs
           JOIN game_results gr ON gr.player_name = fs.player_name AND gr.date = fs.date
           WHERE fs.player_name = ? AND gr.opponent_name = ?""",
        (player_name, opponent_name),
    ).fetchone()
    conn.close()
    return row["avg_pts"] if row and row["avg_pts"] is not None else None


def get_upcoming_matches_for_team(team_name, limit=50):
    """All future scheduled pro_schedule rows involving team_name."""
    conn = get_db()
    rows = conn.execute(
        """SELECT * FROM pro_schedule
           WHERE (team_a = ? OR team_b = ?)
             AND state != 'completed'
             AND start_time >= datetime('now')
           ORDER BY start_time LIMIT ?""",
        (team_name, team_name, limit),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_user_weights(user_id):
    """Return prediction blend weights for a user, with defaults if missing."""
    conn = get_db()
    row = conn.execute(
        "SELECT pred_weight_l3, pred_weight_avg, pred_weight_vs_opp FROM users WHERE id=?",
        (user_id,),
    ).fetchone()
    conn.close()
    if row:
        return {"l3": row["pred_weight_l3"], "avg": row["pred_weight_avg"],
                "vs_opp": row["pred_weight_vs_opp"]}
    return {"l3": 0.5, "avg": 0.3, "vs_opp": 0.2}


def update_user_weights(user_id, w_l3, w_avg, w_opp):
    conn = get_db()
    conn.execute(
        "UPDATE users SET pred_weight_l3=?, pred_weight_avg=?, pred_weight_vs_opp=? WHERE id=?",
        (w_l3, w_avg, w_opp, user_id),
    )
    conn.commit()
    conn.close()


def get_player_pts_bulk(player_names, week_start, week_end):
    """Returns {player_name: {week_pts, season_pts}} for a list of players.
    Queries game_results directly so it works for free agents too."""
    if not player_names:
        return {}
    conn = get_db()
    placeholders = ",".join("?" * len(player_names))
    score_expr = (
        "kills * 3.0 + deaths * -1.0 + assists * 1.5 "
        "+ (cs / 10.0) * 0.5 + CASE WHEN win THEN 2.0 ELSE 0.0 END"
    )
    rows = conn.execute(
        f"""
        SELECT player_name,
               ROUND(SUM(CASE WHEN date BETWEEN ? AND ?
                         THEN {score_expr} ELSE 0 END), 1) AS week_pts,
               ROUND(SUM({score_expr}), 1) AS season_pts
        FROM game_results
        WHERE player_name IN ({placeholders})
          AND player_name != team_name
        GROUP BY player_name
        """,
        [week_start, week_end] + list(player_names),
    ).fetchall()
    conn.close()
    return {r["player_name"]: {"week_pts": r["week_pts"] or 0.0,
                                "season_pts": r["season_pts"] or 0.0}
            for r in rows}


# ── Notifications ─────────────────────────────────────────────────────────────

def insert_notification(fantasy_team_id, message, created_at):
    conn = get_db()
    try:
        conn.execute(
            "INSERT INTO notifications (fantasy_team_id, message, created_at) VALUES (?, ?, ?)",
            (fantasy_team_id, message, created_at),
        )
        conn.commit()
    finally:
        conn.close()


def get_notifications_for_team(team_id):
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM notifications WHERE fantasy_team_id = ? ORDER BY created_at DESC",
        (team_id,),
    ).fetchall()
    conn.close()
    return rows


def get_unread_count(team_id):
    conn = get_db()
    count = conn.execute(
        "SELECT COUNT(*) FROM notifications WHERE fantasy_team_id = ? AND read = 0",
        (team_id,),
    ).fetchone()[0]
    conn.close()
    return count


def mark_all_read(team_id):
    conn = get_db()
    try:
        conn.execute(
            "UPDATE notifications SET read = 1 WHERE fantasy_team_id = ?", (team_id,)
        )
        conn.commit()
    finally:
        conn.close()


def update_team_email(team_id, email):
    conn = get_db()
    try:
        conn.execute(
            "UPDATE fantasy_teams SET email = ? WHERE id = ?", (email, team_id)
        )
        conn.commit()
    finally:
        conn.close()


# ── Draft slot helpers ────────────────────────────────────────────────────────

def get_roster_player_stats(team_id, start_date=None, end_date=None):
    """
    Returns per-player game stats for all players on a team's roster,
    optionally filtered to a date range.

    For player slots: {player_name: {games, avg_kills, avg_deaths, avg_assists,
                                     avg_cs, win_pct, avg_pts}}
    For the Team slot (pro team): keyed by team_pick name with
                                  {games, wins, losses, barons, dragons, win_pct, approx_pts}
    Returns a flat dict keyed by player_name or team_pick name.
    """
    conn = get_db()
    roster = conn.execute(
        "SELECT slot, player_id, team_pick FROM draft_picks WHERE fantasy_team_id = ?",
        (team_id,),
    ).fetchall()
    conn.close()

    result = {}
    date_filter = ""
    params_extra = []
    if start_date and end_date:
        date_filter = " AND gr.date BETWEEN ? AND ?"
        params_extra = [start_date, end_date]

    for row in roster:
        if row["slot"] == "Team" and row["team_pick"]:
            tname = row["team_pick"]
            conn2 = get_db()
            r = conn2.execute(
                f"""
                SELECT COUNT(*) AS games, SUM(win) AS wins,
                       COUNT(*) - SUM(win) AS losses,
                       SUM(barons) AS barons, SUM(dragons) AS dragons,
                       ROUND(AVG(CASE WHEN win THEN 100.0 ELSE 0 END), 0) AS win_pct,
                       SUM(win)*5 + SUM(barons) + SUM(dragons) AS approx_pts
                FROM game_results gr
                WHERE gr.player_name = gr.team_name AND gr.team_name = ?
                {date_filter}
                """,
                [tname] + params_extra,
            ).fetchone()
            conn2.close()
            if r:
                result[tname] = dict(r)
        elif row["player_id"]:
            conn3 = get_db()
            pname = conn3.execute(
                "SELECT player_name FROM players WHERE id = ?", (row["player_id"],)
            ).fetchone()
            conn3.close()
            if not pname:
                continue
            pname = pname["player_name"]
            conn4 = get_db()
            r = conn4.execute(
                f"""
                SELECT COUNT(*) AS games,
                       ROUND(AVG(kills),   2) AS avg_kills,
                       ROUND(AVG(deaths),  2) AS avg_deaths,
                       ROUND(AVG(assists), 2) AS avg_assists,
                       ROUND(AVG(cs),      0) AS avg_cs,
                       ROUND(AVG(CASE WHEN win THEN 100.0 ELSE 0 END), 0) AS win_pct,
                       ROUND(AVG(
                           kills*3.0 + deaths*(-1.0) + assists*1.5 +
                           (cs/10.0)*0.5 + CASE WHEN win THEN 2.0 ELSE 0.0 END
                       ), 2) AS avg_pts
                FROM game_results gr
                WHERE gr.player_name = ? AND gr.player_name != gr.team_name
                {date_filter}
                """,
                [pname] + params_extra,
            ).fetchone()
            conn4.close()
            if r:
                result[pname] = dict(r)
    return result


def get_team_filled_slots(team_id):
    """Return set of slot names that already have a pick for this team."""
    conn = get_db()
    rows = conn.execute(
        """SELECT slot FROM draft_picks
           WHERE fantasy_team_id = ?
             AND (player_id IS NOT NULL OR team_pick IS NOT NULL)""",
        (team_id,),
    ).fetchall()
    conn.close()
    return {r["slot"] for r in rows}


def find_slot_for_player(team_id, player_role):
    """
    Given a player role, return the slot they should fill, or None if no room.
    Priority: exact role slot first, then Flex.
    """
    filled = get_team_filled_slots(team_id)
    if player_role not in filled:
        return player_role
    if "Flex" not in filled:
        return "Flex"
    return None


# ── Draft Queue ────────────────────────────────────────────────────────────────

def get_draft_queue(team_id):
    """Return ordered list of queued entries (players or pro teams) for this team."""
    conn = get_db()
    rows = conn.execute(
        """SELECT q.rank, q.player_id, q.team_pick,
                  p.player_name, p.team_name AS pro_team, p.role
           FROM draft_queue q
           LEFT JOIN players p ON p.id = q.player_id
           WHERE q.team_id = ?
           ORDER BY q.rank""",
        (team_id,),
    ).fetchall()
    conn.close()
    return rows


def set_draft_queue(team_id, queue_items):
    """Replace the entire queue. Each item is 'p:<player_id>' or 't:<team_name>'."""
    conn = get_db()
    try:
        conn.execute("DELETE FROM draft_queue WHERE team_id = ?", (team_id,))
        for rank, item in enumerate(queue_items):
            try:
                if item.startswith("p:"):
                    pid = int(item[2:])
                    conn.execute(
                        "INSERT INTO draft_queue (team_id, player_id, rank) VALUES (?, ?, ?)",
                        (team_id, pid, rank),
                    )
                elif item.startswith("t:"):
                    team_name = item[2:]
                    conn.execute(
                        "INSERT INTO draft_queue (team_id, team_pick, rank) VALUES (?, ?, ?)",
                        (team_id, team_name, rank),
                    )
            except Exception:
                pass
        conn.commit()
    finally:
        conn.close()


def clear_all_draft_queues():
    """Remove all entries from draft_queue (used on full draft reset)."""
    conn = get_db()
    try:
        conn.execute("DELETE FROM draft_queue")
        conn.commit()
    finally:
        conn.close()


def remove_from_all_queues(player_id):
    """Remove a drafted player from every team's queue."""
    conn = get_db()
    try:
        conn.execute("DELETE FROM draft_queue WHERE player_id = ?", (player_id,))
        conn.commit()
    finally:
        conn.close()


def remove_team_from_all_queues(team_name):
    """Remove a drafted pro team from every team's queue."""
    conn = get_db()
    try:
        conn.execute("DELETE FROM draft_queue WHERE team_pick = ?", (team_name,))
        conn.commit()
    finally:
        conn.close()


def get_best_autopick(team_id, drafted_player_ids, drafted_team_names=None):
    """
    Return the best autopick for a team (free-pick draft).
    Priority:
      1. Team's queue: first player that can still be placed in an empty slot.
      2. Pro team pick if Team slot is empty and no players left to place.
      3. Fallback: first alphabetical available player that fits an empty slot.
    Returns dict with 'type' ('player'|'team') and 'player_id'/'team_pick', or None.
    """
    filled       = get_team_filled_slots(team_id)
    drafted_set  = set(drafted_player_ids)
    drafted_names = set(drafted_team_names or [])

    # Helper: can this player role be placed?
    def can_place(role):
        return role not in filled or "Flex" not in filled

    conn = get_db()

    # 1. Walk queue in rank order — each entry is a player or a pro team
    queue = conn.execute(
        """SELECT q.player_id, q.team_pick, p.role
           FROM draft_queue q
           LEFT JOIN players p ON p.id = q.player_id
           WHERE q.team_id = ?
           ORDER BY q.rank""",
        (team_id,),
    ).fetchall()

    for row in queue:
        if row["player_id"] is not None:
            # Player queue entry
            if row["player_id"] not in drafted_set and can_place(row["role"]):
                conn.close()
                return {"type": "player", "player_id": row["player_id"]}
        elif row["team_pick"] is not None:
            # Pro team queue entry — only valid when Team slot is empty
            if "Team" not in filled and row["team_pick"] not in drafted_names:
                conn.close()
                return {"type": "team", "team_pick": row["team_pick"]}

    # 3. Fallback: highest projected points player that fits an open slot
    players = conn.execute(
        """SELECT p.id, p.role,
                  COALESCE(AVG(
                      gr.kills * 3.0 + gr.deaths * (-1.0) + gr.assists * 1.5 +
                      (gr.cs / 10.0) * 0.5 + CASE WHEN gr.win THEN 2.0 ELSE 0.0 END
                  ), 0) AS avg_pts
           FROM players p
           LEFT JOIN game_results gr
               ON gr.player_name = p.player_name
              AND gr.player_name != gr.team_name
           GROUP BY p.id
           ORDER BY avg_pts DESC"""
    ).fetchall()
    conn.close()

    for p in players:
        if p["id"] not in drafted_set and can_place(p["role"]):
            return {"type": "player", "player_id": p["id"]}

    # 4. Team slot fallback: pick highest-scoring available pro team
    if "Team" not in filled:
        conn2 = get_db()
        teams = conn2.execute(
            """SELECT gr.team_name,
                      SUM(CASE WHEN gr.player_name = gr.team_name
                               THEN gr.win * 5 + gr.barons + gr.dragons
                               ELSE 0 END) AS approx_pts
               FROM game_results gr
               GROUP BY gr.team_name
               ORDER BY approx_pts DESC"""
        ).fetchall()
        conn2.close()
        for t in teams:
            if t["team_name"] not in drafted_names:
                return {"type": "team", "team_pick": t["team_name"]}

    return None


# ── Week helpers ──────────────────────────────────────────────────────────────

def get_weeks_with_data():
    """
    Returns list of dicts {iso_year, iso_week, label, start_date, end_date}
    for each ISO week that has game results, newest first.
    ISO week derived from Python (correct), not SQLite strftime.
    """
    from datetime import date as _date
    conn = get_db()
    dates = conn.execute(
        "SELECT DISTINCT date FROM game_results ORDER BY date DESC"
    ).fetchall()
    conn.close()

    seen = set()
    result = []
    for row in dates:
        try:
            d = _date.fromisoformat(row["date"])
        except (ValueError, TypeError):
            continue
        iso = d.isocalendar()
        key = (iso[0], iso[1])  # (iso_year, iso_week)
        if key in seen:
            continue
        seen.add(key)
        yr, wk = iso[0], iso[1]
        start = _date.fromisocalendar(yr, wk, 1)  # Monday
        end   = _date.fromisocalendar(yr, wk, 7)  # Sunday
        result.append({
            "iso_year":   yr,
            "iso_week":   wk,
            "label":      f"{yr} W{wk} ({start.strftime('%b %d')}–{end.strftime('%b %d')})",
            "start_date": str(start),
            "end_date":   str(end),
        })
    return result


def get_players_with_stats_for_range(start_date, end_date, role=None):
    """Like get_players_with_stats but filtered to a specific date range."""
    conn = get_db()
    rows = conn.execute(
        """
        SELECT
            p.id, p.player_name, p.team_name, p.role,
            COALESCE(p.image_url, '')  AS image_url,
            COALESCE(p.region, 'LCK') AS region,
            ft.team_name               AS fantasy_team_name,
            COUNT(gr.id)               AS games,
            COALESCE(ROUND(AVG(gr.kills),   1), 0) AS avg_kills,
            COALESCE(ROUND(AVG(gr.deaths),  1), 0) AS avg_deaths,
            COALESCE(ROUND(AVG(gr.assists), 1), 0) AS avg_assists,
            COALESCE(ROUND(AVG(gr.cs),      0), 0) AS avg_cs,
            COALESCE(ROUND(SUM(
                gr.kills * 3.0 + gr.deaths * -1.0 + gr.assists * 1.5 +
                (gr.cs / 10.0) * 0.5 + CASE WHEN gr.win THEN 2.0 ELSE 0.0 END
            ), 2), 0) AS total_pts,
            COALESCE(ROUND(AVG(
                gr.kills * 3.0 + gr.deaths * -1.0 + gr.assists * 1.5 +
                (gr.cs / 10.0) * 0.5 + CASE WHEN gr.win THEN 2.0 ELSE 0.0 END
            ), 2), 0) AS avg_pts,
            COALESCE(ROUND(AVG(CASE WHEN gr.win THEN 100.0 ELSE 0 END), 0), 0) AS win_pct
        FROM players p
        LEFT JOIN game_results gr
            ON  gr.player_name = p.player_name
            AND gr.player_name != gr.team_name
            AND gr.date BETWEEN ? AND ?
        LEFT JOIN draft_picks dp ON dp.player_id = p.id AND dp.slot != 'Team'
        LEFT JOIN fantasy_teams ft ON dp.fantasy_team_id = ft.id
        GROUP BY p.id
        ORDER BY total_pts DESC, p.team_name, p.role
        """,
        (start_date, end_date),
    ).fetchall()
    conn.close()
    if role:
        rows = [r for r in rows if r["role"] == role]
    return rows


# ── Full season reset ─────────────────────────────────────────────────────────

def full_season_reset():
    """
    Wipes all runtime season data: scores, game results, waivers, matchups,
    trades, rankings, notifications, draft picks, and queues.
    Does NOT delete teams, players, or users.
    """
    conn = get_db()
    try:
        tables = [
            "fantasy_scores",
            "game_results",
            "waiver_claims",
            "waivers",
            "waiver_priority",
            "matchups",
            "week_scores",
            "power_rankings",
            "trade_votes",
            "trade_players",
            "trades",
            "player_form",
            "notifications",
            "draft_picks",
            "draft_queue",
            "queued_moves",
        ]
        for t in tables:
            conn.execute(f"DELETE FROM {t}")
        conn.commit()
    finally:
        conn.close()


# ── Queued Moves ──────────────────────────────────────────────────────────────

def insert_queued_move(move_type, fantasy_team_id, user_id, payload_json, queued_at):
    conn = get_db()
    try:
        cur = conn.execute(
            """INSERT INTO queued_moves
               (move_type, fantasy_team_id, user_id, payload, queued_at)
               VALUES (?, ?, ?, ?, ?)""",
            (move_type, fantasy_team_id, user_id, payload_json, queued_at),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def get_queued_moves_for_team(fantasy_team_id):
    conn = get_db()
    rows = conn.execute(
        """SELECT qm.*, ft.team_name as team_name
           FROM queued_moves qm
           JOIN fantasy_teams ft ON ft.id = qm.fantasy_team_id
           WHERE qm.fantasy_team_id = ? AND qm.status = 'pending'
           ORDER BY qm.queued_at""",
        (fantasy_team_id,),
    ).fetchall()
    conn.close()
    return rows


def get_all_pending_queued_moves():
    conn = get_db()
    rows = conn.execute(
        """SELECT qm.*, ft.team_name as team_name
           FROM queued_moves qm
           JOIN fantasy_teams ft ON ft.id = qm.fantasy_team_id
           WHERE qm.status = 'pending'
           ORDER BY qm.queued_at""",
    ).fetchall()
    conn.close()
    return rows


def cancel_queued_move(move_id, fantasy_team_id):
    """Cancel a pending queued move. Pass fantasy_team_id=None for admin (no ownership check)."""
    conn = get_db()
    try:
        if fantasy_team_id is None:
            conn.execute(
                "UPDATE queued_moves SET status='cancelled' WHERE id=? AND status='pending'",
                (move_id,),
            )
        else:
            conn.execute(
                "UPDATE queued_moves SET status='cancelled' "
                "WHERE id=? AND fantasy_team_id=? AND status='pending'",
                (move_id, fantasy_team_id),
            )
        conn.commit()
        return conn.total_changes > 0
    finally:
        conn.close()


def resolve_queued_move(move_id, status, executed_at, result_note):
    conn = get_db()
    try:
        conn.execute(
            "UPDATE queued_moves SET status=?, executed_at=?, result_note=? WHERE id=?",
            (status, executed_at, result_note, move_id),
        )
        conn.commit()
    finally:
        conn.close()


# ── LCK Schedule / Results ────────────────────────────────────────────────────

def get_lck_games():
    """
    Returns unique pro games derived from team rows, grouped by base_game_id.
    Uses a self-join on base_game_id to pair each game's two teams.
    """
    conn = get_db()
    rows = conn.execute("""
        SELECT
            t1.date,
            CASE WHEN t1.team_name < t2.team_name THEN t1.team_name ELSE t2.team_name END AS team_a,
            CASE WHEN t1.team_name < t2.team_name THEN t2.team_name ELSE t1.team_name END AS team_b,
            t1.series_game_number,
            CASE WHEN t1.team_name <= t2.team_name THEN t1.win ELSE t2.win END AS team_a_win,
            t1.base_game_id
        FROM game_results t1
        JOIN game_results t2
            ON  t2.base_game_id = t1.base_game_id
            AND t2.player_name  = t2.team_name
            AND t2.team_name   != t1.team_name
            AND t1.team_name    < t2.team_name
        WHERE t1.player_name  = t1.team_name
          AND t1.base_game_id IS NOT NULL AND t1.base_game_id != ''
        ORDER BY t1.date DESC, team_a, t1.series_game_number
    """).fetchall()
    conn.close()
    return rows


def get_lck_game_detail(base_game_id):
    """
    Returns player rows for a single game identified by base_game_id,
    with fantasy ownership info.  Excludes team-summary rows.
    """
    conn = get_db()
    rows = conn.execute("""
        SELECT
            gr.player_name, gr.team_name, gr.date, gr.series_game_number,
            gr.kills, gr.deaths, gr.assists, gr.cs, gr.win, gr.champion,
            p.role, p.id AS player_id,
            dp.fantasy_team_id,
            ft.team_name AS fantasy_team_name
        FROM game_results gr
        LEFT JOIN players p ON p.player_name = gr.player_name
        LEFT JOIN draft_picks dp ON dp.player_id = p.id
        LEFT JOIN fantasy_teams ft ON ft.id = dp.fantasy_team_id
        WHERE gr.base_game_id = ?
          AND gr.player_name != gr.team_name
        ORDER BY gr.team_name, p.role
    """, (base_game_id,)).fetchall()
    # Note: fantasy_teams uses 'team_name' not 'name'
    conn.close()
    return rows
