-- Rifty's tables: many leagues, any competition. Needs SQLite 3.37 or newer (STRICT tables).
--
-- How to read it
--   * PRO DATA is shared by every league: competitions, teams, players, games.
--   * LEAGUE DATA always has a league_id. One row in `leagues` is ONE season of one friends league.
--   * Where a table points at a fantasy team it points at (league_id, team id) together, so a row
--     in league 1 cannot refer to a team in league 2. SQLite refuses it (when foreign_keys = ON).
--   * STRICT makes SQLite refuse the wrong type. Without it, a pandas/numpy number is stored as bytes.
--   * Moments are UTC text like 2027-04-06T22:00:00Z (always this shape, so text sorts by time).
--     Days are YYYY-MM-DD. The draft clock uses whole milliseconds.
--   * Queries that read a league table say `WHERE league_id = ?`. A test reads the code and checks.
--   * "One of player_id / pro_team_id": a roster spot holds either a player or a whole pro team.

PRAGMA user_version = 5;

-- ═══ PEOPLE ══════════════════════════════════════════════════════════════════

CREATE TABLE users (
    id              INTEGER PRIMARY KEY,
    username        TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    password_hash   TEXT    NOT NULL,
    display_name    TEXT    NOT NULL,
    email           TEXT,
    time_zone       TEXT    NOT NULL DEFAULT 'Europe/London',
    is_site_admin   INTEGER NOT NULL DEFAULT 0 CHECK (is_site_admin IN (0,1)),  -- runs the website, not a league
    session_version INTEGER NOT NULL DEFAULT 1,      -- +1 on password change: signs out every other device
    quiet_kinds     TEXT    NOT NULL DEFAULT '[]' CHECK (json_valid(quiet_kinds)),      -- messages they don't want, see services/notify.py
    wants_email     INTEGER NOT NULL DEFAULT 0 CHECK (wants_email IN (0,1)),
    created_at      TEXT    NOT NULL
) STRICT;

-- A link with which somebody who has forgotten their password chooses a new one. The site admin makes it. Only a
-- hash is stored, so whoever reads the database cannot use it. One for each person: a new link ends the old one.
CREATE TABLE password_resets (
    user_id    INTEGER PRIMARY KEY REFERENCES users(id),
    token_hash TEXT    NOT NULL UNIQUE,
    made_by    INTEGER NOT NULL REFERENCES users(id),
    expires_at TEXT    NOT NULL
) STRICT;

-- ═══ PRO DATA (shared) ═══════════════════════════════════════════════════════

CREATE TABLE competitions (                          -- "LCK 2027 Rounds 1-2", "Worlds 2027"
    id                   INTEGER PRIMARY KEY,
    code                 TEXT NOT NULL,              -- LCK, LEC, MSI
    year                 INTEGER NOT NULL,
    split                TEXT NOT NULL,              -- 'Cup', 'Rounds 1-2', 'Main event'
    name                 TEXT NOT NULL,              -- what people see
    region               TEXT NOT NULL,              -- 'Korea', 'International'
    kind                 TEXT NOT NULL DEFAULT 'league' CHECK (kind IN ('league','cup','international')),
    time_zone            TEXT NOT NULL,              -- decides which day a series belongs to
    starts_on            TEXT,                       -- NULL = to be announced
    ends_on              TEXT,
    dates_confirmed      INTEGER NOT NULL DEFAULT 0 CHECK (dates_confirmed IN (0,1)),
    lolesports_league_id TEXT,
    is_open              INTEGER NOT NULL DEFAULT 1 CHECK (is_open IN (0,1)),   -- offered when making a league
    UNIQUE (code, year, split)
) STRICT;

-- What each data source calls a competition. A new label found in the data is stored with
-- competition_id NULL, and the site admin says what it is. Nothing guesses.
CREATE TABLE competition_sources (
    source         TEXT NOT NULL,                    -- 'leaguepedia', 'oracle', 'csv', 'legacy'
    source_key     TEXT NOT NULL,                    -- 'LCK/2027 Season/Cup' or 'LCK|2027|Cup'
    competition_id INTEGER REFERENCES competitions(id),
    is_main        INTEGER NOT NULL DEFAULT 0 CHECK (is_main IN (0,1)),         -- the one that is fetched
    games_seen     INTEGER NOT NULL DEFAULT 0,
    last_seen_at   TEXT,
    PRIMARY KEY (source, source_key)
) STRICT;
CREATE UNIQUE INDEX one_main_source ON competition_sources(competition_id) WHERE is_main = 1;

CREATE TABLE pro_teams (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,                 -- renaming a team is one UPDATE here
    short_name TEXT NOT NULL,
    logo_url   TEXT
) STRICT;
CREATE TABLE pro_team_names (                        -- every spelling a source uses
    source      TEXT NOT NULL,
    name        TEXT NOT NULL COLLATE NOCASE,
    pro_team_id INTEGER NOT NULL REFERENCES pro_teams(id),
    PRIMARY KEY (source, name)
) STRICT;

CREATE TABLE players (                               -- a person. Team and role are per competition
    id        INTEGER PRIMARY KEY,
    name      TEXT NOT NULL COLLATE NOCASE,          -- NOT unique: two regions can both have a "Smash"
    image_url TEXT
) STRICT;
CREATE INDEX players_by_name ON players(name);
CREATE TABLE player_names (
    source    TEXT NOT NULL,
    name      TEXT NOT NULL COLLATE NOCASE,          -- the source's own unique id for him if it has one
    player_id INTEGER NOT NULL REFERENCES players(id),
    PRIMARY KEY (source, name)
) STRICT;

CREATE TABLE competition_teams (
    competition_id INTEGER NOT NULL REFERENCES competitions(id),
    pro_team_id    INTEGER NOT NULL REFERENCES pro_teams(id),
    group_name     TEXT NOT NULL DEFAULT '',
    out_since      TEXT,                             -- knocked out. Filled in only once it has happened, and
                                                     -- from then on nobody can draft or add them. NULL = still in
    PRIMARY KEY (competition_id, pro_team_id)
) STRICT;
CREATE TABLE competition_players (                   -- the draft pool
    competition_id INTEGER NOT NULL,
    player_id      INTEGER NOT NULL REFERENCES players(id),
    pro_team_id    INTEGER NOT NULL,
    role           TEXT    NOT NULL CHECK (role IN ('Top','Jungle','Mid','ADC','Support')),
    active         INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0,1)),
    set_by_admin   INTEGER NOT NULL DEFAULT 0 CHECK (set_by_admin IN (0,1)),    -- 1 = a fetch must not change it
    PRIMARY KEY (competition_id, player_id),
    FOREIGN KEY (competition_id, pro_team_id) REFERENCES competition_teams(competition_id, pro_team_id)
) STRICT;

CREATE TABLE pro_series (                            -- a best of 1, 3 or 5, played or still to come
    id             INTEGER PRIMARY KEY,
    competition_id INTEGER NOT NULL REFERENCES competitions(id),
    lolesports_id  TEXT UNIQUE,
    stage          TEXT NOT NULL DEFAULT '',
    team_a_id      INTEGER REFERENCES pro_teams(id), -- NULL = not known yet (later rounds)
    team_b_id      INTEGER REFERENCES pro_teams(id),
    best_of        INTEGER NOT NULL DEFAULT 3 CHECK (best_of IN (1,2,3,5,7)),
    starts_at      TEXT,
    match_date     TEXT NOT NULL,                    -- day it starts, in the competition's time zone. Scores use this
    state          TEXT NOT NULL DEFAULT 'scheduled' CHECK (state IN ('scheduled','live','finished','cancelled')),
    wins_a         INTEGER NOT NULL DEFAULT 0,       -- the real result, from the fixture list. Bonuses and the
                                                     -- number of games come from here, not from which stats arrived
    wins_b         INTEGER NOT NULL DEFAULT 0,
    CHECK (team_a_id IS NULL OR team_b_id IS NULL OR team_a_id <> team_b_id)
) STRICT;
CREATE INDEX pro_series_by_day ON pro_series(competition_id, match_date);

CREATE TABLE pro_games (                             -- one map
    id             INTEGER PRIMARY KEY,
    series_id      INTEGER NOT NULL REFERENCES pro_series(id),
    game_no        INTEGER NOT NULL CHECK (game_no >= 1),
    source         TEXT    NOT NULL,
    source_game_id TEXT    NOT NULL,
    minutes        REAL,
    UNIQUE (series_id, game_no),                     -- the same game from a second source cannot count twice
    UNIQUE (source, source_game_id)
) STRICT;
-- NULL in a statistic means "the source left it blank". It scores nothing and the score is marked partial.
-- It is never stored as 0, because 0 deaths earns a bonus.
CREATE TABLE player_games (
    game_id     INTEGER NOT NULL REFERENCES pro_games(id) ON DELETE CASCADE,
    player_id   INTEGER NOT NULL REFERENCES players(id),
    pro_team_id INTEGER NOT NULL REFERENCES pro_teams(id),       -- the team he played for that day
    champion    TEXT    NOT NULL DEFAULT '',
    kills       INTEGER CHECK (kills >= 0),
    deaths      INTEGER CHECK (deaths >= 0),
    assists     INTEGER CHECK (assists >= 0),
    cs          INTEGER CHECK (cs >= 0),
    win         INTEGER NOT NULL CHECK (win IN (0,1)),
    corrected   INTEGER NOT NULL DEFAULT 0 CHECK (corrected IN (0,1)),          -- 1 = fixed by hand, a fetch must not undo it
    PRIMARY KEY (game_id, player_id)
) STRICT;
CREATE INDEX player_games_by_player ON player_games(player_id);
CREATE TABLE team_games (
    game_id     INTEGER NOT NULL REFERENCES pro_games(id) ON DELETE CASCADE,
    pro_team_id INTEGER NOT NULL REFERENCES pro_teams(id),
    win         INTEGER NOT NULL CHECK (win IN (0,1)),
    deaths      INTEGER CHECK (deaths >= 0),
    barons      INTEGER CHECK (barons >= 0),
    dragons     INTEGER CHECK (dragons >= 0),
    corrected   INTEGER NOT NULL DEFAULT 0 CHECK (corrected IN (0,1)),
    PRIMARY KEY (game_id, pro_team_id)
) STRICT;

-- What the site admin has put right by hand, so that everybody can see it and it can be undone. An import reads this
-- table too: it keeps who really played and who really won, although its source goes on saying something else.
--   player_id and now_player_id    one player's line in the game. They differ if somebody else really played
--   winner_id                      who really won the game
--   game_id NULL                   the pro team and role of player_id in the competition
CREATE TABLE corrections (
    id             INTEGER PRIMARY KEY,
    competition_id INTEGER NOT NULL REFERENCES competitions(id),
    game_id        INTEGER REFERENCES pro_games(id),
    player_id      INTEGER REFERENCES players(id),
    now_player_id  INTEGER REFERENCES players(id),
    winner_id      INTEGER REFERENCES pro_teams(id),
    said           TEXT    NOT NULL,                 -- "Chovy: kills 4 (was 3)."
    before_json    TEXT    NOT NULL CHECK (json_valid(before_json)),            -- what undoing it brings back
    made_by        INTEGER NOT NULL REFERENCES users(id),
    made_at        TEXT    NOT NULL,
    undone_by      INTEGER REFERENCES users(id),
    undone_at      TEXT,
    CHECK ((player_id IS NULL) <> (winner_id IS NULL)),
    CHECK (winner_id IS NULL OR game_id IS NOT NULL),
    CHECK ((undone_by IS NULL) = (undone_at IS NULL))
) STRICT;
CREATE INDEX corrections_by_competition ON corrections(competition_id);

-- Pro standings are not stored: they are added up from pro_series, per competition and group.

-- ═══ LEAGUES ═════════════════════════════════════════════════════════════════

CREATE TABLE leagues (
    id                 INTEGER PRIMARY KEY,
    name               TEXT NOT NULL,                -- "The Baron Pit"
    season_label       TEXT NOT NULL,                -- "LCK 2027 Rounds 1-2"
    status             TEXT NOT NULL DEFAULT 'setup' CHECK (status IN ('setup','drafting','active','complete')),
    max_teams          INTEGER NOT NULL CHECK (max_teams >= 2),
    time_zone          TEXT NOT NULL DEFAULT 'Europe/London',                   -- for league deadlines and quiet hours
    previous_league_id INTEGER UNIQUE REFERENCES leagues(id),                   -- last season of the same group
    champion_team_id   INTEGER,
    created_by         INTEGER REFERENCES users(id),
    created_at         TEXT NOT NULL,
    completed_at       TEXT,
    CHECK ((status = 'complete') = (completed_at IS NOT NULL)),
    FOREIGN KEY (id, champion_team_id) REFERENCES fantasy_teams(league_id, id)
) STRICT;

CREATE TABLE league_competitions (                   -- one or more. position 1 is played first
    league_id      INTEGER NOT NULL REFERENCES leagues(id),
    competition_id INTEGER NOT NULL REFERENCES competitions(id),
    position       INTEGER NOT NULL,
    in_pool        INTEGER NOT NULL DEFAULT 1 CHECK (in_pool IN (0,1)),         -- can its players be added now? When Rounds 3-5
                                                     -- take over from Rounds 1-2, one goes to 0 and the other to 1
    PRIMARY KEY (league_id, competition_id),
    UNIQUE (league_id, position)
) STRICT;

-- The rules in force from a given day. Before the season there is one row ('0001-01-01').
-- A change during the season adds a row dated at the start of the next week, so a day is always
-- scored with the rules it was played under. services/rules.py checks the contents.
CREATE TABLE league_rules (
    league_id    INTEGER NOT NULL REFERENCES leagues(id),
    applies_from TEXT    NOT NULL,
    rules_json   TEXT    NOT NULL CHECK (json_valid(rules_json)),
    PRIMARY KEY (league_id, applies_from)
) STRICT;

CREATE TABLE fantasy_teams (
    id          INTEGER PRIMARY KEY,
    league_id   INTEGER NOT NULL REFERENCES leagues(id),
    name        TEXT    NOT NULL COLLATE NOCASE CHECK (length(name) BETWEEN 1 AND 40),
    waiver_rank INTEGER,                             -- 1 = first choice. NULL before the draft
    colour      TEXT CHECK (colour IN ('blue','clay','ochre','green','teal','lilac','violet','slate')),
                                                     -- of its bands and pages. NULL = the one that goes with its place, see helpers.py
    UNIQUE (league_id, name),
    UNIQUE (league_id, id)                           -- lets other tables point at (league, team) together
) STRICT;

-- How a team's crest looks, if somebody has chosen. No row = the usual one, a shield in the team's colour with a sign.
-- With both a recipe and a picture the picture is shown, and the recipe comes back when it is taken off.
CREATE TABLE team_crests (
    league_id       INTEGER NOT NULL,
    fantasy_team_id INTEGER NOT NULL,
    recipe          TEXT CHECK (json_valid(recipe)),                             -- a built one, see crests.py for what is in it
    picture         BLOB CHECK (length(picture) <= 204800),                      -- an uploaded one. In here, so that backups have it
    file_name       TEXT,                            -- of the picture, "3f0c1ab2.webp". It is made from what is in the file
    PRIMARY KEY (league_id, fantasy_team_id),
    CHECK ((picture IS NULL) = (file_name IS NULL)),
    CHECK (recipe IS NOT NULL OR picture IS NOT NULL),
    FOREIGN KEY (league_id, fantasy_team_id) REFERENCES fantasy_teams(league_id, id)
) STRICT;

CREATE TABLE league_members (                        -- who is in, what they may do, which team is theirs
    league_id       INTEGER NOT NULL REFERENCES leagues(id),
    user_id         INTEGER NOT NULL REFERENCES users(id),
    role            TEXT    NOT NULL DEFAULT 'manager' CHECK (role IN ('commissioner','manager')),
    fantasy_team_id INTEGER,                         -- NULL = runs the league but does not play
    joined_at       TEXT    NOT NULL,
    PRIMARY KEY (league_id, user_id),
    FOREIGN KEY (league_id, fantasy_team_id) REFERENCES fantasy_teams(league_id, id)
) STRICT;
CREATE INDEX leagues_of_user ON league_members(user_id);

CREATE TABLE league_invites (
    token           TEXT PRIMARY KEY CHECK (length(token) >= 20),               -- secrets.token_urlsafe(16)
    league_id       INTEGER NOT NULL REFERENCES leagues(id),
    fantasy_team_id INTEGER,                         -- set = take over this team; NULL = start a new one
    created_by      INTEGER NOT NULL REFERENCES users(id),
    expires_at      TEXT    NOT NULL,
    uses_left       INTEGER NOT NULL CHECK (uses_left >= 0),
    FOREIGN KEY (league_id, fantasy_team_id) REFERENCES fantasy_teams(league_id, id)
) STRICT;

CREATE TABLE league_log (                            -- rule changes, commissioner actions, corrections
    id        INTEGER PRIMARY KEY,
    league_id INTEGER NOT NULL REFERENCES leagues(id),
    at        TEXT    NOT NULL,
    user_id   INTEGER REFERENCES users(id),          -- NULL = the server
    action    TEXT    NOT NULL,                      -- 'rules', 'trade_forced', 'roster_corrected', 'week_closed'
    message   TEXT    NOT NULL,                      -- the sentence members read
    detail    TEXT    NOT NULL DEFAULT '{}' CHECK (json_valid(detail))
) STRICT;
CREATE INDEX league_log_by_time ON league_log(league_id, at);

-- ═══ WEEKS, MATCHUPS, ROSTERS, SCORES ════════════════════════════════════════

-- A "week" is any scoring period with real dates. For an event it is a stage ("Swiss", 9 days).
-- Open, locked, in play and provisional are worked out from the clock. Only "final" is stored.
CREATE TABLE fantasy_weeks (
    league_id    INTEGER NOT NULL REFERENCES leagues(id),
    week_no      INTEGER NOT NULL CHECK (week_no >= 1),                          -- 1 to N inside the league
    label        TEXT    NOT NULL,                                               -- 'Week 3', 'Semi-finals', 'Swiss'
    kind         TEXT    NOT NULL DEFAULT 'regular' CHECK (kind IN ('regular','playoff')),
    starts_on    TEXT    NOT NULL,
    ends_on      TEXT    NOT NULL,
    locks_at     TEXT,                                                           -- NULL = never locks
    unlocks_at   TEXT,
    claims_at    TEXT,                               -- the one waiver run of this week; NULL = rolling waivers
    claims_done_at   TEXT,
    unlock_done_at   TEXT,                           -- queued moves have been played out
    finalised_at     TEXT,
    by_hand          INTEGER NOT NULL DEFAULT 0 CHECK (by_hand IN (0,1)),        -- 1 = dates typed by the commissioner; a new fixture list leaves them alone
    PRIMARY KEY (league_id, week_no),
    CHECK (starts_on <= ends_on),
    CHECK ((locks_at IS NULL) = (unlocks_at IS NULL)),
    CHECK (locks_at IS NULL OR locks_at < unlocks_at)
) STRICT;
CREATE TRIGGER weeks_no_overlap_insert BEFORE INSERT ON fantasy_weeks
WHEN EXISTS (SELECT 1 FROM fantasy_weeks w WHERE w.league_id = NEW.league_id
             AND NEW.starts_on <= w.ends_on AND w.starts_on <= NEW.ends_on)
BEGIN SELECT RAISE(ABORT, 'weeks overlap'); END;
CREATE TRIGGER weeks_no_overlap_update BEFORE UPDATE OF starts_on, ends_on ON fantasy_weeks
WHEN EXISTS (SELECT 1 FROM fantasy_weeks w WHERE w.league_id = NEW.league_id AND w.week_no <> OLD.week_no
             AND NEW.starts_on <= w.ends_on AND w.starts_on <= NEW.ends_on)
BEGIN SELECT RAISE(ABORT, 'weeks overlap'); END;

-- Two weeks can never both be locked: there would be no time left for moves.
CREATE TRIGGER locks_no_overlap_insert BEFORE INSERT ON fantasy_weeks
WHEN EXISTS (SELECT 1 FROM fantasy_weeks w WHERE w.league_id = NEW.league_id
             AND NEW.locks_at < w.unlocks_at AND w.locks_at < NEW.unlocks_at)
BEGIN SELECT RAISE(ABORT, 'locks overlap'); END;
CREATE TRIGGER locks_no_overlap_update BEFORE UPDATE OF locks_at, unlocks_at ON fantasy_weeks
WHEN EXISTS (SELECT 1 FROM fantasy_weeks w WHERE w.league_id = NEW.league_id AND w.week_no <> OLD.week_no
             AND NEW.locks_at < w.unlocks_at AND w.locks_at < NEW.unlocks_at)
BEGIN SELECT RAISE(ABORT, 'locks overlap'); END;

-- A bye has no row. In a playoff bracket the teams are NULL until the earlier round is decided.
CREATE TABLE matchups (
    id             INTEGER PRIMARY KEY,
    league_id      INTEGER NOT NULL,
    week_no        INTEGER NOT NULL,
    kind           TEXT    NOT NULL DEFAULT 'regular' CHECK (kind IN ('regular','playoff')),
    home_team_id   INTEGER,
    away_team_id   INTEGER,
    home_points    REAL,                             -- written when final, and again if a result is corrected
    away_points    REAL,
    winner_team_id INTEGER,                          -- NULL when final = a draw (regular weeks only)
    is_final       INTEGER NOT NULL DEFAULT 0 CHECK (is_final IN (0,1)),
    bracket        TEXT,                             -- 'main', or 'upper'/'lower' in 2026
    round_no       INTEGER,
    home_seed      INTEGER,                          -- a playoff tie goes to the better seed
    away_seed      INTEGER,
    next_matchup_id INTEGER,                         -- where the winner goes
    next_side       TEXT CHECK (next_side IN ('home','away')),
    UNIQUE (league_id, id),
    CHECK (home_team_id <> away_team_id),
    CHECK (kind = 'playoff' OR (home_team_id IS NOT NULL AND away_team_id IS NOT NULL)),
    CHECK (winner_team_id IS NULL OR winner_team_id IN (home_team_id, away_team_id)),
    CHECK (is_final = 0 OR (home_points IS NOT NULL AND away_points IS NOT NULL)),
    CHECK (is_final = 0 OR kind = 'regular' OR winner_team_id IS NOT NULL),
    FOREIGN KEY (league_id, week_no)        REFERENCES fantasy_weeks(league_id, week_no),
    FOREIGN KEY (league_id, home_team_id)   REFERENCES fantasy_teams(league_id, id),
    FOREIGN KEY (league_id, away_team_id)   REFERENCES fantasy_teams(league_id, id),
    FOREIGN KEY (league_id, next_matchup_id) REFERENCES matchups(league_id, id)
) STRICT;
-- `kind` is part of the rule because a week of the imported 2026 season can hold both a regular and a playoff matchup.
CREATE UNIQUE INDEX one_home_matchup_a_week ON matchups(league_id, week_no, kind, home_team_id);
CREATE UNIQUE INDEX one_away_matchup_a_week ON matchups(league_id, week_no, kind, away_team_id);

-- Who held each slot, and for which days it counted. to_date NULL = still there.
-- Rows are closed, never edited, so the roster of any past day can always be read back:
--   from_date <= day AND (to_date IS NULL OR to_date >= day)
-- Only services/rosters.py writes to this table.
CREATE TABLE roster_spots (
    id              INTEGER PRIMARY KEY,
    league_id       INTEGER NOT NULL,
    fantasy_team_id INTEGER NOT NULL,
    slot            TEXT    NOT NULL,                -- a slot name from the league's rules
    player_id       INTEGER REFERENCES players(id),
    pro_team_id     INTEGER REFERENCES pro_teams(id),
    role            TEXT    NOT NULL CHECK (role IN ('Top','Jungle','Mid','ADC','Support','Team')),
                                                     -- his role when this team got him. It stays his role until he
                                                     -- leaves, even if he is benched or drops out of the pool
    from_date       TEXT    NOT NULL,
    to_date         TEXT,
    how             TEXT    NOT NULL CHECK (how IN ('draft','add','claim','trade','commissioner','moved')),
    CHECK ((player_id IS NULL) <> (pro_team_id IS NULL)),
    CHECK ((role = 'Team') = (pro_team_id IS NOT NULL)),
    CHECK (to_date IS NULL OR from_date <= to_date),
    FOREIGN KEY (league_id, fantasy_team_id) REFERENCES fantasy_teams(league_id, id)
) STRICT;
CREATE UNIQUE INDEX one_owner_per_player   ON roster_spots(league_id, player_id)             WHERE to_date IS NULL AND player_id IS NOT NULL;
CREATE UNIQUE INDEX one_owner_per_pro_team ON roster_spots(league_id, pro_team_id)           WHERE to_date IS NULL AND pro_team_id IS NOT NULL;
CREATE UNIQUE INDEX one_holder_per_slot    ON roster_spots(league_id, fantasy_team_id, slot) WHERE to_date IS NULL;
CREATE INDEX roster_spots_by_day ON roster_spots(league_id, from_date, to_date);

-- The three indexes above guard today. These two guard every day, past ones included.
CREATE TRIGGER one_owner_any_day_insert BEFORE INSERT ON roster_spots
WHEN EXISTS (SELECT 1 FROM roster_spots r WHERE r.league_id = NEW.league_id
             AND (r.player_id = NEW.player_id OR r.pro_team_id = NEW.pro_team_id OR (r.fantasy_team_id = NEW.fantasy_team_id AND r.slot = NEW.slot))
             AND r.from_date <= COALESCE(NEW.to_date, '9999') AND NEW.from_date <= COALESCE(r.to_date, '9999'))
BEGIN SELECT RAISE(ABORT, 'already owned on that day'); END;
CREATE TRIGGER one_owner_any_day_update BEFORE UPDATE ON roster_spots
WHEN EXISTS (SELECT 1 FROM roster_spots r WHERE r.league_id = NEW.league_id AND r.id <> OLD.id
             AND (r.player_id = NEW.player_id OR r.pro_team_id = NEW.pro_team_id OR (r.fantasy_team_id = NEW.fantasy_team_id AND r.slot = NEW.slot))
             AND r.from_date <= COALESCE(NEW.to_date, '9999') AND NEW.from_date <= COALESCE(r.to_date, '9999'))
BEGIN SELECT RAISE(ABORT, 'already owned on that day'); END;

CREATE TABLE scores (                                -- can always be rebuilt from games + rosters + rules
    league_id       INTEGER NOT NULL,
    match_date      TEXT    NOT NULL,
    fantasy_team_id INTEGER NOT NULL,
    slot            TEXT    NOT NULL,
    player_id       INTEGER REFERENCES players(id),
    pro_team_id     INTEGER REFERENCES pro_teams(id),
    games           INTEGER NOT NULL,
    points          REAL    NOT NULL,
    is_partial      INTEGER NOT NULL DEFAULT 0 CHECK (is_partial IN (0,1)),      -- some stats or a whole game are missing; the page says so
    PRIMARY KEY (league_id, match_date, fantasy_team_id, slot),
    CHECK ((player_id IS NULL) <> (pro_team_id IS NULL)),
    FOREIGN KEY (league_id, fantasy_team_id) REFERENCES fantasy_teams(league_id, id)
) STRICT;

-- ═══ MOVES AND TRADES ════════════════════════════════════════════════════════

CREATE TABLE waivers (                               -- a dropped player waiting to be claimed
    id                 INTEGER PRIMARY KEY,
    league_id          INTEGER NOT NULL,
    player_id          INTEGER REFERENCES players(id),
    pro_team_id        INTEGER REFERENCES pro_teams(id),
    dropped_by_team_id INTEGER NOT NULL,
    dropped_at         TEXT NOT NULL,
    clears_at          TEXT NOT NULL,
    status             TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','claimed','cleared')),
    UNIQUE (league_id, id),
    CHECK ((player_id IS NULL) <> (pro_team_id IS NULL)),
    FOREIGN KEY (league_id, dropped_by_team_id) REFERENCES fantasy_teams(league_id, id)
) STRICT;
CREATE UNIQUE INDEX one_open_waiver_player ON waivers(league_id, player_id)   WHERE status = 'open' AND player_id IS NOT NULL;
CREATE UNIQUE INDEX one_open_waiver_team   ON waivers(league_id, pro_team_id) WHERE status = 'open' AND pro_team_id IS NOT NULL;

-- Every add, claim and drop is one row, whether it happened at once, is queued for unlock, or failed.
CREATE TABLE roster_moves (
    id               INTEGER PRIMARY KEY,
    league_id        INTEGER NOT NULL,
    fantasy_team_id  INTEGER NOT NULL,
    kind             TEXT NOT NULL CHECK (kind IN ('add','claim','drop')),
    add_player_id    INTEGER REFERENCES players(id),
    add_pro_team_id  INTEGER REFERENCES pro_teams(id),
    drop_player_id   INTEGER REFERENCES players(id),
    drop_pro_team_id INTEGER REFERENCES pro_teams(id),
    waiver_id        INTEGER,                        -- a claim belongs to ONE waiver, so it cannot fire weeks later
    status           TEXT NOT NULL CHECK (status IN ('queued','waiting','done','failed','cancelled')),
    reason           TEXT,                           -- why it failed, in words
    submitted_by     INTEGER REFERENCES users(id),
    submitted_at     TEXT NOT NULL,
    resolved_at      TEXT,
    CHECK (add_player_id  IS NULL OR add_pro_team_id  IS NULL),
    CHECK (drop_player_id IS NULL OR drop_pro_team_id IS NULL),
    CHECK ((kind = 'drop') = (add_player_id IS NULL AND add_pro_team_id IS NULL)),
    CHECK (kind <> 'drop' OR drop_player_id IS NOT NULL OR drop_pro_team_id IS NOT NULL),
    CHECK (kind <> 'claim' OR waiver_id IS NOT NULL),
    CHECK ((status IN ('queued','waiting')) = (resolved_at IS NULL)),
    FOREIGN KEY (league_id, fantasy_team_id) REFERENCES fantasy_teams(league_id, id),
    FOREIGN KEY (league_id, waiver_id)       REFERENCES waivers(league_id, id)
) STRICT;
CREATE INDEX roster_moves_open ON roster_moves(league_id, status);
CREATE UNIQUE INDEX one_claim_per_team ON roster_moves(waiver_id, fantasy_team_id) WHERE status = 'waiting';

CREATE TABLE trades (
    id           INTEGER PRIMARY KEY,
    league_id    INTEGER NOT NULL,
    from_team_id INTEGER NOT NULL,
    to_team_id   INTEGER NOT NULL,
    status       TEXT NOT NULL DEFAULT 'offered'
                 CHECK (status IN ('offered','accepted','completed','declined','withdrawn','vetoed','failed')),
    note         TEXT NOT NULL DEFAULT '',
    offered_at   TEXT NOT NULL,
    completes_at TEXT,                               -- veto end, or unlock if later. Set when accepted
    resolved_at  TEXT,
    reason       TEXT,
    UNIQUE (league_id, id),
    CHECK (from_team_id <> to_team_id),
    CHECK (status <> 'accepted' OR completes_at IS NOT NULL),
    FOREIGN KEY (league_id, from_team_id) REFERENCES fantasy_teams(league_id, id),
    FOREIGN KEY (league_id, to_team_id)   REFERENCES fantasy_teams(league_id, id)
) STRICT;
CREATE TABLE trade_items (
    league_id   INTEGER NOT NULL,
    trade_id    INTEGER NOT NULL,
    giver_id    INTEGER NOT NULL,                    -- the fantasy team giving this up
    player_id   INTEGER REFERENCES players(id),
    pro_team_id INTEGER REFERENCES pro_teams(id),
    UNIQUE (trade_id, player_id),                    -- the same player cannot be offered twice
    UNIQUE (trade_id, pro_team_id),
    CHECK ((player_id IS NULL) <> (pro_team_id IS NULL)),
    FOREIGN KEY (league_id, trade_id) REFERENCES trades(league_id, id),
    FOREIGN KEY (league_id, giver_id) REFERENCES fantasy_teams(league_id, id)
) STRICT;
CREATE TABLE trade_votes (
    league_id       INTEGER NOT NULL,
    trade_id        INTEGER NOT NULL,
    fantasy_team_id INTEGER NOT NULL,
    veto            INTEGER NOT NULL CHECK (veto IN (0,1)),
    PRIMARY KEY (trade_id, fantasy_team_id),
    FOREIGN KEY (league_id, trade_id)        REFERENCES trades(league_id, id),
    FOREIGN KEY (league_id, fantasy_team_id) REFERENCES fantasy_teams(league_id, id)
) STRICT;

-- ═══ DRAFT ═══════════════════════════════════════════════════════════════════
-- Private to one manager: draft_queue_items, and chosen_* and choice_* in draft_teams. Pages send them only to that team.

CREATE TABLE drafts (
    id           INTEGER PRIMARY KEY,
    league_id    INTEGER NOT NULL REFERENCES leagues(id),
    kind         TEXT    NOT NULL DEFAULT 'real'  CHECK (kind IN ('real','mock')),
    status       TEXT    NOT NULL DEFAULT 'lobby' CHECK (status IN ('lobby','running','paused','complete','cancelled')),
    scheduled_at TEXT,
    pick_seconds INTEGER CHECK (pick_seconds >= 10),                             -- NULL = no clock
    turn_no      INTEGER NOT NULL DEFAULT 1,
    deadline_ms  INTEGER,                            -- the only thing that can start an autopick
    is_countdown INTEGER NOT NULL DEFAULT 0 CHECK (is_countdown IN (0,1)),       -- 1 = the short countdown of a manager who is away
    paused_ms    INTEGER,                            -- time left when it was paused
    tick_ms      INTEGER,                            -- last sign of life. A gap means the server was down
    version      INTEGER NOT NULL DEFAULT 1,         -- goes up on every change; browsers ask "newer than 57?"
    setup_json   TEXT    NOT NULL DEFAULT '{}' CHECK (json_valid(setup_json)),   -- roster, draft rules and projections, frozen at kick-off
    created_by   INTEGER REFERENCES users(id),
    UNIQUE (league_id, id)
) STRICT;
CREATE UNIQUE INDEX one_real_draft ON drafts(league_id) WHERE kind = 'real' AND status <> 'cancelled';
-- A finished real draft stays finished: rosters were built from it.
-- Mistakes found afterwards: rosters.correct(). A new draft for a later stage: a new league.
CREATE TRIGGER finished_draft_u BEFORE UPDATE OF status ON drafts WHEN OLD.kind = 'real' AND OLD.status = 'complete' AND NEW.status <> 'complete'
BEGIN SELECT RAISE(ABORT, 'the draft is finished'); END;
CREATE TRIGGER finished_draft_d BEFORE DELETE ON drafts WHEN OLD.kind = 'real' AND OLD.status = 'complete'
BEGIN SELECT RAISE(ABORT, 'the draft is finished'); END;

CREATE TABLE draft_teams (
    league_id INTEGER NOT NULL, draft_id INTEGER NOT NULL, team_id INTEGER NOT NULL,
    seat         INTEGER NOT NULL,                   -- 1 = first pick
    is_bot       INTEGER NOT NULL DEFAULT 0 CHECK (is_bot IN (0,1)),
    ready        INTEGER NOT NULL DEFAULT 0 CHECK (ready IN (0,1)),
    autopick     INTEGER NOT NULL DEFAULT 0 CHECK (autopick IN (0,1)),
    misses       INTEGER NOT NULL DEFAULT 0,
    last_seen_ms INTEGER,
    chosen_player_id   INTEGER REFERENCES players(id),    -- selected in the room this turn, not confirmed yet.
    chosen_pro_team_id INTEGER REFERENCES pro_teams(id),  -- Used first if time runs out
    choice_no    INTEGER NOT NULL DEFAULT 0,         -- goes up each time the two lines above change, also when they are cleared
    choice_page  TEXT,                               -- the open page that made this choice, and which of its taps it was.
    choice_tap   INTEGER,                            -- An older tap is refused with these three, see Tap in services/draft.py
    list_no      INTEGER NOT NULL DEFAULT 0,         -- goes up each time their list in draft_queue_items changes
    my_version   INTEGER NOT NULL DEFAULT 1,         -- goes up when this manager's queue or choice changes, so his other devices notice
    PRIMARY KEY (draft_id, team_id),
    UNIQUE (league_id, draft_id, team_id),
    UNIQUE (draft_id, seat),
    CHECK (chosen_player_id IS NULL OR chosen_pro_team_id IS NULL),
    FOREIGN KEY (league_id, draft_id) REFERENCES drafts(league_id, id) ON DELETE CASCADE,
    FOREIGN KEY (league_id, team_id)  REFERENCES fantasy_teams(league_id, id)
) STRICT;
CREATE TABLE draft_turns (                           -- the whole order, written at kick-off
    league_id INTEGER NOT NULL, draft_id INTEGER NOT NULL, turn_no INTEGER NOT NULL, round_no INTEGER NOT NULL, team_id INTEGER NOT NULL,
    PRIMARY KEY (draft_id, turn_no),
    UNIQUE (league_id, draft_id, turn_no, team_id),
    FOREIGN KEY (league_id, draft_id, team_id) REFERENCES draft_teams(league_id, draft_id, team_id) ON DELETE CASCADE
) STRICT;
CREATE TABLE draft_selections (
    league_id INTEGER NOT NULL, draft_id INTEGER NOT NULL, turn_no INTEGER NOT NULL, team_id INTEGER NOT NULL,
    player_id   INTEGER REFERENCES players(id),
    pro_team_id INTEGER REFERENCES pro_teams(id),
    role        TEXT NOT NULL,
    source      TEXT NOT NULL CHECK (source IN ('manual','chosen','queue','auto','commissioner','bot')),
    made_by     INTEGER REFERENCES users(id),        -- NULL = the server
    made_ms     INTEGER NOT NULL,
    token       TEXT NOT NULL,                       -- made by the browser, so a repeated tap is harmless
    PRIMARY KEY (draft_id, turn_no),                 -- one pick per turn
    UNIQUE (draft_id, player_id),                    -- one owner (NULLs do not clash)
    UNIQUE (draft_id, pro_team_id),
    UNIQUE (draft_id, token),
    CHECK ((player_id IS NULL) <> (pro_team_id IS NULL)),
    FOREIGN KEY (league_id, draft_id, turn_no, team_id) REFERENCES draft_turns(league_id, draft_id, turn_no, team_id) ON DELETE CASCADE
) STRICT;
CREATE TABLE draft_queue_items (                     -- kept when a player is taken, so an undo gives him back
    league_id INTEGER NOT NULL, draft_id INTEGER NOT NULL, team_id INTEGER NOT NULL, position INTEGER NOT NULL,
    player_id   INTEGER REFERENCES players(id),
    pro_team_id INTEGER REFERENCES pro_teams(id),
    PRIMARY KEY (draft_id, team_id, position),
    UNIQUE (draft_id, team_id, player_id),
    UNIQUE (draft_id, team_id, pro_team_id),
    CHECK ((player_id IS NULL) <> (pro_team_id IS NULL)),
    FOREIGN KEY (league_id, draft_id, team_id) REFERENCES draft_teams(league_id, draft_id, team_id) ON DELETE CASCADE
) STRICT;
CREATE TABLE draft_events (                          -- never put a queue or an unconfirmed choice in here: everyone reads it
    league_id INTEGER NOT NULL, draft_id INTEGER NOT NULL,
    version  INTEGER NOT NULL, at_ms INTEGER NOT NULL, kind TEXT NOT NULL,
    by_user  INTEGER REFERENCES users(id),
    detail   TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(detail)),
    PRIMARY KEY (draft_id, version),
    FOREIGN KEY (league_id, draft_id) REFERENCES drafts(league_id, id) ON DELETE CASCADE
) STRICT;

-- ═══ MESSAGES, JOBS, SITE ════════════════════════════════════════════════════

CREATE TABLE notifications (
    id         INTEGER PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    league_id  INTEGER REFERENCES leagues(id),
    kind       TEXT NOT NULL DEFAULT '',             -- 'trade', 'draft' and so on, see services/notify.py
    message    TEXT NOT NULL,
    link       TEXT,
    once_key   TEXT,                                 -- 'week:2:3'. Nobody gets two messages with the same key
    created_at TEXT NOT NULL,
    read_at    TEXT,
    UNIQUE (user_id, once_key)                       -- several NULLs do not clash
) STRICT;
CREATE INDEX notifications_by_user ON notifications(user_id, read_at);

-- Days to score again, one row per league, written in the same transaction as the new games.
-- A row goes away only when that league has been scored, so one broken league cannot hold up another.
CREATE TABLE scores_due (
    league_id  INTEGER NOT NULL REFERENCES leagues(id),
    match_date TEXT    NOT NULL,
    added_at   TEXT    NOT NULL,
    last_error TEXT,
    PRIMARY KEY (league_id, match_date)
) STRICT;

CREATE TABLE job_runs (                              -- shown on /site, so a failure is visible
    id          INTEGER PRIMARY KEY,
    job         TEXT NOT NULL,                       -- 'results', 'schedule', 'league_work', 'backup'
    league_id   INTEGER REFERENCES leagues(id),
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    status      TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running','ok','failed')),
    detail      TEXT NOT NULL DEFAULT ''
) STRICT;
CREATE INDEX job_runs_by_job ON job_runs(job, started_at);

CREATE TABLE site_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT;   -- champion icon version, CSV address

-- ═══ A FINISHED LEAGUE IS READ-ONLY ══════════════════════════════════════════
-- Results, rosters, rules, teams, moves, trades and the draft cannot change, even through buggy code.
-- To fix a mistake, set the league back to 'active' first (site admin only, logged).
-- Still allowed on purpose: members and invites (someone may need to be let in to see last year),
-- the log, and messages. Games are shared by all leagues, so they can be corrected; the finished
-- league's stored scores do not move.

-- INSERT OR REPLACE deletes the old row without running the delete rule, so it needs a rule of its own.
CREATE TRIGGER done_league_i BEFORE INSERT ON leagues WHEN EXISTS (SELECT 1 FROM leagues WHERE id = NEW.id AND status = 'complete') BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_league_u BEFORE UPDATE ON leagues WHEN OLD.status = 'complete' AND NEW.status = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_league_d BEFORE DELETE ON leagues WHEN OLD.status = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_scores_i BEFORE INSERT ON scores WHEN (SELECT status FROM leagues WHERE id = NEW.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_scores_u BEFORE UPDATE ON scores WHEN 'complete' IN (SELECT status FROM leagues WHERE id IN (OLD.league_id, NEW.league_id)) BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_scores_d BEFORE DELETE ON scores WHEN (SELECT status FROM leagues WHERE id = OLD.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_roster_spots_i BEFORE INSERT ON roster_spots WHEN (SELECT status FROM leagues WHERE id = NEW.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_roster_spots_u BEFORE UPDATE ON roster_spots WHEN 'complete' IN (SELECT status FROM leagues WHERE id IN (OLD.league_id, NEW.league_id)) BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_roster_spots_d BEFORE DELETE ON roster_spots WHEN (SELECT status FROM leagues WHERE id = OLD.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_matchups_i BEFORE INSERT ON matchups WHEN (SELECT status FROM leagues WHERE id = NEW.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_matchups_u BEFORE UPDATE ON matchups WHEN 'complete' IN (SELECT status FROM leagues WHERE id IN (OLD.league_id, NEW.league_id)) BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_matchups_d BEFORE DELETE ON matchups WHEN (SELECT status FROM leagues WHERE id = OLD.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_fantasy_weeks_i BEFORE INSERT ON fantasy_weeks WHEN (SELECT status FROM leagues WHERE id = NEW.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_fantasy_weeks_u BEFORE UPDATE ON fantasy_weeks WHEN 'complete' IN (SELECT status FROM leagues WHERE id IN (OLD.league_id, NEW.league_id)) BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_fantasy_weeks_d BEFORE DELETE ON fantasy_weeks WHEN (SELECT status FROM leagues WHERE id = OLD.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_league_rules_i BEFORE INSERT ON league_rules WHEN (SELECT status FROM leagues WHERE id = NEW.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_league_rules_u BEFORE UPDATE ON league_rules WHEN 'complete' IN (SELECT status FROM leagues WHERE id IN (OLD.league_id, NEW.league_id)) BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_league_rules_d BEFORE DELETE ON league_rules WHEN (SELECT status FROM leagues WHERE id = OLD.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_league_competitions_i BEFORE INSERT ON league_competitions WHEN (SELECT status FROM leagues WHERE id = NEW.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_league_competitions_u BEFORE UPDATE ON league_competitions WHEN 'complete' IN (SELECT status FROM leagues WHERE id IN (OLD.league_id, NEW.league_id)) BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_league_competitions_d BEFORE DELETE ON league_competitions WHEN (SELECT status FROM leagues WHERE id = OLD.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_fantasy_teams_i BEFORE INSERT ON fantasy_teams WHEN (SELECT status FROM leagues WHERE id = NEW.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_fantasy_teams_u BEFORE UPDATE ON fantasy_teams WHEN 'complete' IN (SELECT status FROM leagues WHERE id IN (OLD.league_id, NEW.league_id)) BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_fantasy_teams_d BEFORE DELETE ON fantasy_teams WHEN (SELECT status FROM leagues WHERE id = OLD.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_team_crests_i BEFORE INSERT ON team_crests WHEN (SELECT status FROM leagues WHERE id = NEW.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_team_crests_u BEFORE UPDATE ON team_crests WHEN 'complete' IN (SELECT status FROM leagues WHERE id IN (OLD.league_id, NEW.league_id)) BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_team_crests_d BEFORE DELETE ON team_crests WHEN (SELECT status FROM leagues WHERE id = OLD.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_waivers_i BEFORE INSERT ON waivers WHEN (SELECT status FROM leagues WHERE id = NEW.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_waivers_u BEFORE UPDATE ON waivers WHEN 'complete' IN (SELECT status FROM leagues WHERE id IN (OLD.league_id, NEW.league_id)) BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_waivers_d BEFORE DELETE ON waivers WHEN (SELECT status FROM leagues WHERE id = OLD.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_roster_moves_i BEFORE INSERT ON roster_moves WHEN (SELECT status FROM leagues WHERE id = NEW.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_roster_moves_u BEFORE UPDATE ON roster_moves WHEN 'complete' IN (SELECT status FROM leagues WHERE id IN (OLD.league_id, NEW.league_id)) BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_roster_moves_d BEFORE DELETE ON roster_moves WHEN (SELECT status FROM leagues WHERE id = OLD.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_trades_i BEFORE INSERT ON trades WHEN (SELECT status FROM leagues WHERE id = NEW.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_trades_u BEFORE UPDATE ON trades WHEN 'complete' IN (SELECT status FROM leagues WHERE id IN (OLD.league_id, NEW.league_id)) BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_trades_d BEFORE DELETE ON trades WHEN (SELECT status FROM leagues WHERE id = OLD.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_trade_items_i BEFORE INSERT ON trade_items WHEN (SELECT status FROM leagues WHERE id = NEW.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_trade_items_u BEFORE UPDATE ON trade_items WHEN 'complete' IN (SELECT status FROM leagues WHERE id IN (OLD.league_id, NEW.league_id)) BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_trade_items_d BEFORE DELETE ON trade_items WHEN (SELECT status FROM leagues WHERE id = OLD.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_trade_votes_i BEFORE INSERT ON trade_votes WHEN (SELECT status FROM leagues WHERE id = NEW.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_trade_votes_u BEFORE UPDATE ON trade_votes WHEN 'complete' IN (SELECT status FROM leagues WHERE id IN (OLD.league_id, NEW.league_id)) BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_trade_votes_d BEFORE DELETE ON trade_votes WHEN (SELECT status FROM leagues WHERE id = OLD.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_drafts_i BEFORE INSERT ON drafts WHEN (SELECT status FROM leagues WHERE id = NEW.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_drafts_u BEFORE UPDATE ON drafts WHEN 'complete' IN (SELECT status FROM leagues WHERE id IN (OLD.league_id, NEW.league_id)) BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_drafts_d BEFORE DELETE ON drafts WHEN (SELECT status FROM leagues WHERE id = OLD.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_draft_teams_i BEFORE INSERT ON draft_teams WHEN (SELECT status FROM leagues WHERE id = NEW.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_draft_teams_u BEFORE UPDATE ON draft_teams WHEN 'complete' IN (SELECT status FROM leagues WHERE id IN (OLD.league_id, NEW.league_id)) BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_draft_teams_d BEFORE DELETE ON draft_teams WHEN (SELECT status FROM leagues WHERE id = OLD.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_draft_turns_i BEFORE INSERT ON draft_turns WHEN (SELECT status FROM leagues WHERE id = NEW.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_draft_turns_u BEFORE UPDATE ON draft_turns WHEN 'complete' IN (SELECT status FROM leagues WHERE id IN (OLD.league_id, NEW.league_id)) BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_draft_turns_d BEFORE DELETE ON draft_turns WHEN (SELECT status FROM leagues WHERE id = OLD.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_draft_selections_i BEFORE INSERT ON draft_selections WHEN (SELECT status FROM leagues WHERE id = NEW.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_draft_selections_u BEFORE UPDATE ON draft_selections WHEN 'complete' IN (SELECT status FROM leagues WHERE id IN (OLD.league_id, NEW.league_id)) BEGIN SELECT RAISE(ABORT, 'league is complete'); END;
CREATE TRIGGER done_draft_selections_d BEFORE DELETE ON draft_selections WHEN (SELECT status FROM leagues WHERE id = OLD.league_id) = 'complete' BEGIN SELECT RAISE(ABORT, 'league is complete'); END;

-- ═══ VIEWS (saved SELECTs, nothing is stored) ════════════════════════════════

CREATE VIEW roster_now AS
SELECT league_id, fantasy_team_id, slot, player_id, pro_team_id, role, from_date, how
FROM roster_spots WHERE to_date IS NULL;

-- Everyone who can be drafted or added in a league right now: active, team not knocked out, competition
-- open to the league. If two regions are open and he is in both, the later one decides team and role.
-- Players already on a roster are read from roster_now, never from here: they may have left the pool.
CREATE VIEW league_players AS
SELECT league_id, player_id, pro_team_id, role, competition_id FROM (
    SELECT lc.league_id, cp.player_id, cp.pro_team_id, cp.role, cp.competition_id,
           ROW_NUMBER() OVER (PARTITION BY lc.league_id, cp.player_id ORDER BY lc.position DESC) AS newest
    FROM league_competitions lc
    JOIN competition_players cp ON cp.competition_id = lc.competition_id
    JOIN competition_teams ct   ON ct.competition_id = cp.competition_id AND ct.pro_team_id = cp.pro_team_id
    WHERE lc.in_pool = 1 AND cp.active = 1 AND ct.out_since IS NULL
) WHERE newest = 1;

CREATE VIEW league_pro_teams AS
SELECT DISTINCT lc.league_id, ct.pro_team_id
FROM league_competitions lc JOIN competition_teams ct ON ct.competition_id = lc.competition_id
WHERE lc.in_pool = 1 AND ct.out_since IS NULL;

-- Week totals are added up on request, so they can never disagree with the daily scores.
CREATE VIEW week_points AS
SELECT w.league_id, w.week_no, s.fantasy_team_id, ROUND(SUM(s.points), 2) AS points, MAX(s.is_partial) AS is_partial
FROM fantasy_weeks w
JOIN scores s ON s.league_id = w.league_id AND s.match_date BETWEEN w.starts_on AND w.ends_on
GROUP BY w.league_id, w.week_no, s.fantasy_team_id;
