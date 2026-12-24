-- The tables of the 2026 app, exactly as it made them. Only the tests of scripts/migrate_2026.py use this.

CREATE TABLE draft_picks (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            fantasy_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
            player_id       INTEGER REFERENCES players(id),
            team_pick       TEXT,
            slot            TEXT NOT NULL CHECK(slot IN ('Top','Jungle','Mid','ADC','Support','Flex','Team')),
            UNIQUE(fantasy_team_id, slot)
        );

CREATE TABLE draft_queue (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                team_id   INTEGER NOT NULL REFERENCES fantasy_teams(id),
                player_id INTEGER REFERENCES players(id),
                team_pick TEXT,
                rank      INTEGER NOT NULL DEFAULT 0
            );

CREATE TABLE fantasy_scores (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            date            TEXT NOT NULL,
            fantasy_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
            player_name     TEXT NOT NULL,
            slot            TEXT NOT NULL,
            points          REAL DEFAULT 0.0
        );

CREATE TABLE fantasy_teams (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_name  TEXT NOT NULL,
            team_name   TEXT NOT NULL UNIQUE
        , email TEXT);

CREATE TABLE game_results (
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
        , base_game_id TEXT DEFAULT '');

CREATE TABLE league_settings (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

CREATE TABLE matchups (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            week_number    INTEGER NOT NULL,
            home_team_id   INTEGER NOT NULL REFERENCES fantasy_teams(id),
            away_team_id   INTEGER NOT NULL REFERENCES fantasy_teams(id),
            home_points    REAL,
            away_points    REAL,
            winner_team_id INTEGER REFERENCES fantasy_teams(id),
            status         TEXT NOT NULL DEFAULT 'scheduled'
        , match_type TEXT NOT NULL DEFAULT 'regular', bracket TEXT DEFAULT NULL, playoff_round INTEGER DEFAULT NULL);

CREATE TABLE notifications (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            fantasy_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
            message         TEXT NOT NULL,
            created_at      TEXT NOT NULL,
            read            INTEGER NOT NULL DEFAULT 0
        );

CREATE TABLE player_form (
            player_name     TEXT PRIMARY KEY,
            season_avg      REAL NOT NULL DEFAULT 0.0,
            last_3_avg      REAL NOT NULL DEFAULT 0.0,
            form_indicator  TEXT NOT NULL DEFAULT 'neutral',
            last_updated    TEXT NOT NULL,
            avg_ppg_wins    REAL NOT NULL DEFAULT 0.0,
            avg_ppg_losses  REAL NOT NULL DEFAULT 0.0
        );

CREATE TABLE players (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            player_name TEXT NOT NULL UNIQUE,
            team_name   TEXT NOT NULL,
            role        TEXT NOT NULL CHECK(role IN ('Top','Jungle','Mid','ADC','Support'))
        , image_url TEXT, region TEXT NOT NULL DEFAULT 'LCK');

CREATE TABLE power_rankings (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            week_number     INTEGER NOT NULL,
            fantasy_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
            rank            INTEGER NOT NULL,
            weighted_score  REAL NOT NULL,
            previous_rank   INTEGER,
            blurb           TEXT,
            calculated_at   TEXT NOT NULL,
            UNIQUE(week_number, fantasy_team_id)
        );

CREATE TABLE pro_schedule (
            match_id       TEXT PRIMARY KEY,
            league_id      TEXT NOT NULL,
            start_time     TEXT NOT NULL,
            state          TEXT NOT NULL,
            team_a         TEXT NOT NULL,
            team_b         TEXT NOT NULL,
            best_of        INTEGER NOT NULL DEFAULT 3,
            last_refreshed TEXT NOT NULL
        );

CREATE TABLE pro_standings (
            team_name      TEXT PRIMARY KEY,
            league_id      TEXT NOT NULL,
            tournament_id  TEXT,
            stage_name     TEXT,
            wins           INTEGER NOT NULL DEFAULT 0,
            losses         INTEGER NOT NULL DEFAULT 0,
            rank           INTEGER,
            last_refreshed TEXT NOT NULL
        );

CREATE TABLE queued_moves (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            move_type       TEXT NOT NULL,
            fantasy_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
            user_id         INTEGER REFERENCES users(id),
            payload         TEXT NOT NULL,
            queued_at       TEXT NOT NULL,
            status          TEXT NOT NULL DEFAULT 'pending',
            executed_at     TEXT,
            result_note     TEXT
        );

CREATE TABLE team_logos (
            team_name TEXT PRIMARY KEY,
            logo_url  TEXT NOT NULL
        );

CREATE TABLE trade_players (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                trade_id  INTEGER NOT NULL REFERENCES trades(id),
                player_id INTEGER REFERENCES players(id),
                team_pick TEXT,
                direction TEXT NOT NULL
            );

CREATE TABLE trade_votes (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_id       INTEGER NOT NULL REFERENCES trades(id),
            voting_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
            vote           TEXT NOT NULL,
            UNIQUE(trade_id, voting_team_id)
        );

CREATE TABLE trades (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            offering_team_id  INTEGER NOT NULL REFERENCES fantasy_teams(id),
            receiving_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
            status            TEXT NOT NULL DEFAULT 'pending',
            offered_at        TEXT NOT NULL,
            resolved_at       TEXT
        );

CREATE TABLE users (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            username         TEXT NOT NULL UNIQUE,
            password_hash    TEXT NOT NULL,
            is_admin         INTEGER DEFAULT 0,
            fantasy_team_id  INTEGER REFERENCES fantasy_teams(id)
        , pred_weight_l3  REAL NOT NULL DEFAULT 0.5, pred_weight_avg REAL NOT NULL DEFAULT 0.3, pred_weight_vs_opp REAL NOT NULL DEFAULT 0.2);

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
            );

CREATE TABLE waiver_priority (
            fantasy_team_id  INTEGER PRIMARY KEY REFERENCES fantasy_teams(id),
            priority_rank    INTEGER NOT NULL
        );

CREATE TABLE waivers (
                id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                player_id          INTEGER REFERENCES players(id),
                team_pick          TEXT,
                dropped_by_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
                date_dropped       TEXT NOT NULL,
                expires_at         TEXT NOT NULL,
                status             TEXT NOT NULL DEFAULT 'pending'
            );

CREATE TABLE week_scores (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            week_number     INTEGER NOT NULL,
            fantasy_team_id INTEGER NOT NULL REFERENCES fantasy_teams(id),
            total_points    REAL NOT NULL DEFAULT 0.0,
            UNIQUE(week_number, fantasy_team_id)
        );

CREATE INDEX idx_pro_schedule_teams ON pro_schedule(team_a, team_b);

CREATE INDEX idx_pro_schedule_window ON pro_schedule(start_time);

CREATE INDEX idx_pro_standings_rank ON pro_standings(rank);
