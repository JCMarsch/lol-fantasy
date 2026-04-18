-- LoL Fantasy — Points System Audit Queries
-- Run against a snapshot of lol_fantasy.db (read-only).
-- Used to quantify BO3 fairness findings documented in AUDIT.md.

-- ─── Q1: Series length distribution ──────────────────────────────────────────
-- One row per (date, LCK team). `games_played` is the max series_game_number
-- that team appeared in on that date, `wins` is series wins.
-- Expect pairs of rows per series: 2-0 sweep → both teams show games_played=2;
-- 2-1 series → both teams show games_played=3.
SELECT date,
       team_name,
       MAX(series_game_number) AS games_played,
       SUM(win)                AS wins
FROM game_results
WHERE player_name = team_name
GROUP BY date, team_name
ORDER BY date, team_name;

-- ─── Q2: Games played per LCK player this season ─────────────────────────────
-- Variance here = fairness risk. A player whose team had more 3-game series
-- accumulates more scoring surface than a peer whose team was swept 2-0.
SELECT player_name,
       team_name,
       COUNT(*) AS games_played
FROM game_results
WHERE player_name != team_name
GROUP BY player_name, team_name
ORDER BY games_played DESC, team_name;

-- ─── Q3: Fantasy-scoring contribution by series_game_number ──────────────────
-- Using default weights: kill*3 + death*-1 + assist*1.5 + (cs/10)*0.5 + win*2.
-- Game 3 rows exist ONLY in 2-1 series; those points would not exist if the
-- same series had been a 2-0 sweep.
WITH player_pts AS (
  SELECT series_game_number,
         kills*3.0 + deaths*-1.0 + assists*1.5 + (cs/10.0)*0.5 + win*2.0 AS pts
  FROM game_results
  WHERE player_name != team_name
)
SELECT series_game_number,
       COUNT(*)               AS player_game_rows,
       ROUND(SUM(pts), 1)     AS total_pts,
       ROUND(AVG(pts), 2)     AS avg_pts_per_game
FROM player_pts
GROUP BY series_game_number
ORDER BY series_game_number;

-- Team-slot points by game number (wins*5 + barons + dragons; bonuses ignored).
SELECT series_game_number,
       COUNT(*)                                          AS team_game_rows,
       ROUND(SUM(win*5.0 + barons + dragons), 1)         AS total_team_pts
FROM game_results
WHERE player_name = team_name
GROUP BY series_game_number
ORDER BY series_game_number;

-- ─── Q4: Does the BO3 issue actually swing fantasy matchups? ─────────────────
-- Per-fantasy-team, per-date scoring (for manual recompute under alternative
-- scoring rules such as PPG normalization).
SELECT ft.team_name  AS fantasy_team,
       fs.date,
       ROUND(SUM(fs.points), 2) AS day_pts
FROM fantasy_scores fs
JOIN fantasy_teams ft ON fs.fantasy_team_id = ft.id
GROUP BY ft.team_name, fs.date
ORDER BY ft.team_name, fs.date;

-- Matchup results (as currently scored — no normalization).
SELECT m.week_number                                        AS wk,
       h.team_name                                          AS home,
       m.home_points,
       a.team_name                                          AS away,
       m.away_points,
       CASE WHEN m.winner_team_id = m.home_team_id THEN h.team_name
            WHEN m.winner_team_id = m.away_team_id THEN a.team_name
            ELSE '-' END                                    AS winner,
       m.status
FROM matchups m
JOIN fantasy_teams h ON m.home_team_id = h.id
JOIN fantasy_teams a ON m.away_team_id = a.id
ORDER BY m.week_number, m.id;

-- ─── Q5: Has the clean-sweep bonus ever fired? ───────────────────────────────
-- scoring._detect_clean_sweeps() requires total==3 AND wins==3 on one date.
-- In LCK BO3 format the series ends at 2 wins, so a team cannot play 3 games
-- AND win all 3 in a single BO3. Expect zero rows.
SELECT date,
       team_name,
       SUM(win)  AS wins,
       COUNT(*)  AS games
FROM game_results
WHERE player_name = team_name
GROUP BY date, team_name
HAVING games = 3 AND wins = 3;

-- ─── Q6 (bonus): Per-series view with game-by-game scoring ───────────────────
-- Groups both teams of a series together via frozen set of (team, opponent).
SELECT gr.date,
       gr.team_name,
       gr.opponent_name,
       gr.series_game_number,
       gr.win,
       gr.barons,
       gr.dragons
FROM game_results gr
WHERE gr.player_name = gr.team_name
ORDER BY gr.date, MIN(gr.team_name, gr.opponent_name), gr.series_game_number;
