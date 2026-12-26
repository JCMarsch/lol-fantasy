"""SQL for running a league: making it, its people and teams, invites, weeks, and what happened in it."""

import json

from database import connection as db


# ── The league itself ────────────────────────────────────────────────────────

def add_league(name, season_label, max_teams, time_zone, created_by, now, previous_league_id=None):
    db.query("""INSERT INTO leagues (name, season_label, max_teams, time_zone, created_by, created_at, previous_league_id)
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
             (name, season_label, max_teams, time_zone, created_by, now, previous_league_id))
    return db.one("SELECT last_insert_rowid() AS id")["id"]


def just_made(user_id, name, competition_id, since):
    """The league this person made a moment ago with the same answers, or None."""
    return db.one("""SELECT l.id FROM leagues l JOIN league_competitions lc ON lc.league_id = l.id
                     WHERE l.created_by = ? AND l.name = ? AND lc.competition_id = ? AND l.created_at >= ?
                       AND l.status = 'setup' AND l.previous_league_id IS NULL  -- all leagues""",
                  (user_id, name, competition_id, since))


def add_competition(league_id, competition_id):
    """The first releases have one competition for each league, so it is always the first."""
    db.query("INSERT INTO league_competitions (league_id, competition_id, position) VALUES (?, ?, 1)",
             (league_id, competition_id))


def competition_of(league_id):
    """The competition this league follows, or None if it has not got one."""
    return db.one("""SELECT c.* FROM league_competitions lc JOIN competitions c ON c.id = lc.competition_id
                     WHERE lc.league_id = ? ORDER BY lc.position DESC LIMIT 1""", (league_id,))


def add_first_rules(league_id, league_rules):
    """The rules before the season. Later changes go through rules.change()."""
    db.query("INSERT INTO league_rules (league_id, applies_from, rules_json) VALUES (?, '0001-01-01', ?)",
             (league_id, json.dumps(league_rules)))


def save_first_rules(league_id, league_rules):
    """Before the season there is only this one row."""
    db.query("UPDATE league_rules SET rules_json = ? WHERE league_id = ? AND applies_from = '0001-01-01'",
             (json.dumps(league_rules), league_id))


def rule_dates(league_id):
    """The days from which rules apply, the newest first. Empty if the league has no rules yet."""
    rows = db.query("SELECT applies_from FROM league_rules WHERE league_id = ? ORDER BY applies_from DESC", (league_id,))
    return [row["applies_from"] for row in rows]


def set_name(league_id, name):
    db.query("UPDATE leagues SET name = ? WHERE id = ?", (name, league_id))


def set_max_teams(league_id, max_teams):
    db.query("UPDATE leagues SET max_teams = ? WHERE id = ?", (max_teams, league_id))


def set_status(league_id, status):
    db.query("UPDATE leagues SET status = ? WHERE id = ?", (status, league_id))


def finish(league_id, champion_team_id, now):
    """From here on the database itself refuses changes to the season."""
    db.query("UPDATE leagues SET status = 'complete', completed_at = ?, champion_team_id = ? WHERE id = ?",
             (now, champion_team_id, league_id))


def reopen(league_id, status):
    """A finished league can change again. The champion stays until the league is closed the next time."""
    db.query("UPDATE leagues SET status = ?, completed_at = NULL WHERE id = ?", (status, league_id))


def all_leagues():
    """For the site admin: every league, the running ones first, and the names of those who run it."""
    return db.query("""
        -- all leagues
        SELECT l.*, (SELECT COUNT(*) FROM fantasy_teams t WHERE t.league_id = l.id) AS teams,
               (SELECT GROUP_CONCAT(u.display_name, ', ') FROM league_members m JOIN users u ON u.id = m.user_id
                WHERE m.league_id = l.id AND m.role = 'commissioner') AS run_by
        FROM leagues l ORDER BY l.status = 'complete', l.id DESC""")


def next_league(league_id):
    """The season that followed this one, or None."""
    return db.one("SELECT * FROM leagues WHERE previous_league_id = ?", (league_id,))


def champion_of(league_id):
    """Name and season of a finished league, its champion and who managed them, and the season before."""
    return db.one("""SELECT l.id, l.season_label, l.previous_league_id, t.name AS team_name,
                            (SELECT u.display_name FROM league_members m JOIN users u ON u.id = m.user_id
                             WHERE m.league_id = l.id AND m.fantasy_team_id = t.id ORDER BY m.joined_at LIMIT 1) AS manager
                     FROM leagues l LEFT JOIN fantasy_teams t ON t.league_id = ? AND t.id = l.champion_team_id
                     WHERE l.id = ?""", (league_id, league_id))


# ── People and teams ─────────────────────────────────────────────────────────

def members(league_id):
    """Everybody in the league, those who run it first."""
    return db.query("""SELECT m.*, u.display_name, u.username, t.name AS team_name
                       FROM league_members m JOIN users u ON u.id = m.user_id
                       LEFT JOIN fantasy_teams t ON t.league_id = m.league_id AND t.id = m.fantasy_team_id
                       WHERE m.league_id = ?
                       ORDER BY m.role, m.fantasy_team_id IS NULL, m.fantasy_team_id""", (league_id,))


def add_member(league_id, user_id, role, team_id, now):
    db.query("INSERT INTO league_members (league_id, user_id, role, fantasy_team_id, joined_at) VALUES (?, ?, ?, ?, ?)",
             (league_id, user_id, role, team_id, now))


def set_role(league_id, user_id, role):
    db.query("UPDATE league_members SET role = ? WHERE league_id = ? AND user_id = ?", (role, league_id, user_id))


def set_team_of(league_id, user_id, team_id):
    db.query("UPDATE league_members SET fantasy_team_id = ? WHERE league_id = ? AND user_id = ?",
             (team_id, league_id, user_id))


def remove_member(league_id, user_id):
    db.query("DELETE FROM league_members WHERE league_id = ? AND user_id = ?", (league_id, user_id))


def add_team(league_id, name, colour=None):
    db.query("INSERT INTO fantasy_teams (league_id, name, colour) VALUES (?, ?, ?)", (league_id, name, colour))
    return db.one("SELECT last_insert_rowid() AS id")["id"]


def team_named(league_id, name):
    """Capitals do not matter: the column is NOCASE."""
    return db.one("SELECT * FROM fantasy_teams WHERE league_id = ? AND name = ?", (league_id, name))


def rename_team(league_id, team_id, name):
    db.query("UPDATE fantasy_teams SET name = ? WHERE league_id = ? AND id = ?", (name, league_id, team_id))


def set_colour(league_id, team_id, colour):
    db.query("UPDATE fantasy_teams SET colour = ? WHERE league_id = ? AND id = ?", (colour, league_id, team_id))


def crest(league_id, team_id):
    """What the team has chosen, with the picture itself. None = nothing, so it wears the usual one."""
    return db.one("SELECT * FROM team_crests WHERE league_id = ? AND fantasy_team_id = ?", (league_id, team_id))


def save_crest(league_id, team_id, recipe, picture=None, file_name=None):
    """In the place of what was there. recipe = JSON text."""
    db.query("""INSERT INTO team_crests (league_id, fantasy_team_id, recipe, picture, file_name) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (league_id, fantasy_team_id) DO UPDATE
                SET recipe = excluded.recipe, picture = excluded.picture, file_name = excluded.file_name""", (league_id, team_id, recipe, picture, file_name))


def delete_crest(league_id, team_id):
    db.query("DELETE FROM team_crests WHERE league_id = ? AND fantasy_team_id = ?", (league_id, team_id))


def copy_crest(league_id, team_id, new_league_id, new_team_id):
    """Into the next season."""
    db.query("""INSERT INTO team_crests (league_id, fantasy_team_id, recipe, picture, file_name)
                SELECT ?, ?, recipe, picture, file_name FROM team_crests WHERE league_id = ? AND fantasy_team_id = ?""",
             (new_league_id, new_team_id, league_id, team_id))


def delete_team(league_id, team_id):
    """Only before the season. Its invites, its crest and its place in the draft lobby and in practice drafts go too."""
    delete_crest(league_id, team_id)
    db.query("DELETE FROM drafts WHERE league_id = ? AND kind = 'mock'", (league_id,))
    db.query("DELETE FROM draft_queue_items WHERE league_id = ? AND team_id = ?", (league_id, team_id))
    db.query("DELETE FROM draft_teams WHERE league_id = ? AND team_id = ?", (league_id, team_id))
    db.query("DELETE FROM league_invites WHERE league_id = ? AND fantasy_team_id = ?", (league_id, team_id))
    db.query("UPDATE league_members SET fantasy_team_id = NULL WHERE league_id = ? AND fantasy_team_id = ?",
             (league_id, team_id))
    db.query("DELETE FROM fantasy_teams WHERE league_id = ? AND id = ?", (league_id, team_id))


def close_seat_gaps(league_id, draft_id):
    """After a team has left the draft lobby everybody behind it moves up: seats 1, 3, 4 become 1, 2, 3."""
    seats = db.query("SELECT team_id FROM draft_teams WHERE league_id = ? AND draft_id = ? ORDER BY seat", (league_id, draft_id))
    for number, seat in enumerate(seats, 1):
        db.query("UPDATE draft_teams SET seat = ? WHERE league_id = ? AND draft_id = ? AND team_id = ?",
                 (number, league_id, draft_id, seat["team_id"]))


# ── Invites ──────────────────────────────────────────────────────────────────

def add_invite(token, league_id, team_id, created_by, expires_at, uses):
    db.query("""INSERT INTO league_invites (token, league_id, fantasy_team_id, created_by, expires_at, uses_left)
                VALUES (?, ?, ?, ?, ?, ?)""", (token, league_id, team_id, created_by, expires_at, uses))


def invite(token):
    """The invite behind a link, whoever asks: a link is all an invited person has."""
    return db.one("SELECT * FROM league_invites WHERE token = ?  -- all leagues", (token,))


def open_invites(league_id, now):
    """Links that still work, the one for new teams first."""
    return db.query("""SELECT * FROM league_invites
                       WHERE league_id = ? AND expires_at > ? AND uses_left > 0
                       ORDER BY fantasy_team_id IS NOT NULL, fantasy_team_id, expires_at DESC""", (league_id, now))


def use_invite(league_id, token):
    db.query("UPDATE league_invites SET uses_left = uses_left - 1 WHERE league_id = ? AND token = ?", (league_id, token))


def end_invites(league_id, team_id):
    """The links for this team stop working. team_id None = the links for new teams."""
    db.query("DELETE FROM league_invites WHERE league_id = ? AND fantasy_team_id IS ?", (league_id, team_id))


# ── Weeks ────────────────────────────────────────────────────────────────────

def weeks(league_id):
    """With first_start = when the first match of the week begins, or None."""
    return db.query("""
        SELECT w.*, (SELECT MIN(s.starts_at) FROM league_competitions lc
                     JOIN pro_series s ON s.competition_id = lc.competition_id
                     WHERE lc.league_id = w.league_id AND s.match_date BETWEEN w.starts_on AND w.ends_on
                       AND s.state <> 'cancelled') AS first_start
        FROM fantasy_weeks w WHERE w.league_id = ? ORDER BY w.week_no""", (league_id,))


def played_days(league_id):
    """{(competition id, day)}: every day inside a week of this league that has statistics."""
    rows = db.query("""SELECT DISTINCT s.competition_id, s.match_date
                       FROM fantasy_weeks w
                       JOIN league_competitions lc ON lc.league_id = w.league_id
                       JOIN pro_series s ON s.competition_id = lc.competition_id
                                        AND s.match_date BETWEEN w.starts_on AND w.ends_on
                       WHERE w.league_id = ? AND EXISTS (SELECT 1 FROM pro_games g WHERE g.series_id = s.id)""", (league_id,))
    return {(row["competition_id"], row["match_date"]) for row in rows}


def drop_week(league_id, week_no):
    db.query("DELETE FROM fantasy_weeks WHERE league_id = ? AND week_no = ?", (league_id, week_no))


def renumber_week(league_id, old_number, new_number):
    """The label follows, if it was only "Week 5"."""
    db.query("""UPDATE fantasy_weeks SET week_no = ?, label = CASE WHEN label = ? THEN ? ELSE label END
                WHERE league_id = ? AND week_no = ?""",
             (new_number, f"Week {old_number}", f"Week {new_number}", league_id, old_number))


def set_week_kinds(league_id, first_playoff_week):
    """This week and the later ones are for the playoffs, the ones before it are not."""
    db.query("UPDATE fantasy_weeks SET kind = CASE WHEN week_no >= ? THEN 'playoff' ELSE 'regular' END WHERE league_id = ?",
             (first_playoff_week, league_id))


def has_matchups(league_id):
    return db.one("SELECT 1 FROM matchups WHERE league_id = ? LIMIT 1", (league_id,)) is not None


# ── How many players there are ───────────────────────────────────────────────

def players_by_role(competition_id):
    """{"Top": 10, ...}: who can be picked in this competition. Empty before its squads are known."""
    rows = db.query("""SELECT cp.role, COUNT(*) AS number FROM competition_players cp
                       JOIN competition_teams ct ON ct.competition_id = cp.competition_id AND ct.pro_team_id = cp.pro_team_id
                       WHERE cp.competition_id = ? AND cp.active = 1 AND ct.out_since IS NULL
                       GROUP BY cp.role""", (competition_id,))
    return {row["role"]: row["number"] for row in rows}


def teams_still_in(competition_id):
    return db.one("SELECT COUNT(*) AS number FROM competition_teams WHERE competition_id = ? AND out_since IS NULL",
                  (competition_id,))["number"]


def match_days(competition_id):
    """[(day, stage)] of every match that has not been cancelled, in order."""
    rows = db.query("""SELECT DISTINCT match_date, stage FROM pro_series
                       WHERE competition_id = ? AND state <> 'cancelled' ORDER BY match_date""", (competition_id,))
    return [(row["match_date"], row["stage"]) for row in rows]


# ── Rosters, for the page that corrects them ─────────────────────────────────

def owned(league_id):
    """Everybody on a roster now: slot, role, name and which fantasy team."""
    return db.query("""SELECT r.fantasy_team_id, r.slot, r.role, r.player_id, r.pro_team_id,
                              COALESCE(p.name, t.name) AS name
                       FROM roster_now r LEFT JOIN players p ON p.id = r.player_id
                       LEFT JOIN pro_teams t ON t.id = r.pro_team_id
                       WHERE r.league_id = ? ORDER BY r.fantasy_team_id, name""", (league_id,))


def free_players(league_id):
    return db.query("""SELECT lp.player_id, lp.role, p.name, t.short_name AS pro_team
                       FROM league_players lp JOIN players p ON p.id = lp.player_id
                       JOIN pro_teams t ON t.id = lp.pro_team_id
                       WHERE lp.league_id = ? AND lp.player_id NOT IN
                             (SELECT player_id FROM roster_now WHERE league_id = ? AND player_id IS NOT NULL)
                       ORDER BY p.name COLLATE NOCASE""", (league_id, league_id))


def free_pro_teams(league_id):
    return db.query("""SELECT lt.pro_team_id, t.name FROM league_pro_teams lt JOIN pro_teams t ON t.id = lt.pro_team_id
                       WHERE lt.league_id = ? AND lt.pro_team_id NOT IN
                             (SELECT pro_team_id FROM roster_now WHERE league_id = ? AND pro_team_id IS NOT NULL)
                       ORDER BY t.name COLLATE NOCASE""", (league_id, league_id))


# ── What happened ────────────────────────────────────────────────────────────

# Who has the team today. A team nobody manages is called by its own name.
_WHO = """(SELECT u.display_name FROM league_members m JOIN users u ON u.id = m.user_id
           WHERE m.league_id = {0}.league_id AND m.fantasy_team_id = {1} ORDER BY m.joined_at LIMIT 1)"""


def done_moves(league_id):
    """Adds, claims and drops that went through, the newest first. manager = who did it, even if somebody else has
    the team by now. Moves of 2026 do not say who, so there it is who has the team."""
    return db.query(f"""
        SELECT x.id, x.kind, x.fantasy_team_id, x.resolved_at AS at, x.add_player_id, x.add_pro_team_id,
               x.drop_player_id, x.drop_pro_team_id, f.name AS team_name,
               COALESCE((SELECT u.display_name FROM users u WHERE u.id = x.submitted_by), {_WHO.format("x", "x.fantasy_team_id")}) AS manager,
               COALESCE(ap.name, at.name) AS added, COALESCE(dp.name, dt.name) AS dropped
        FROM roster_moves x JOIN fantasy_teams f ON f.league_id = x.league_id AND f.id = x.fantasy_team_id
        LEFT JOIN players ap ON ap.id = x.add_player_id LEFT JOIN pro_teams at ON at.id = x.add_pro_team_id
        LEFT JOIN players dp ON dp.id = x.drop_player_id LEFT JOIN pro_teams dt ON dt.id = x.drop_pro_team_id
        WHERE x.league_id = ? AND x.status = 'done' ORDER BY x.resolved_at DESC, x.id DESC""", (league_id,))


def done_trades(league_id):
    return db.query(f"""
        SELECT x.id, x.from_team_id, x.to_team_id, x.resolved_at AS at, a.name AS from_name, b.name AS to_name,
               {_WHO.format("x", "x.from_team_id")} AS from_manager, {_WHO.format("x", "x.to_team_id")} AS to_manager
        FROM trades x JOIN fantasy_teams a ON a.league_id = x.league_id AND a.id = x.from_team_id
        JOIN fantasy_teams b ON b.league_id = x.league_id AND b.id = x.to_team_id
        WHERE x.league_id = ? AND x.status = 'completed' ORDER BY x.resolved_at DESC, x.id DESC""", (league_id,))


def traded(league_id):
    """Everybody in the league's trades: which trade, who gave them, and their name."""
    return db.query("""SELECT i.trade_id, i.giver_id, i.player_id, i.pro_team_id, COALESCE(p.name, t.name) AS name
                       FROM trade_items i LEFT JOIN players p ON p.id = i.player_id LEFT JOIN pro_teams t ON t.id = i.pro_team_id
                       WHERE i.league_id = ? ORDER BY i.trade_id, name""", (league_id,))


def log_lines(league_id):
    """Rule changes and what the commissioner did, the newest first."""
    return db.query("""SELECT x.*, u.display_name AS who FROM league_log x LEFT JOIN users u ON u.id = x.user_id
                       WHERE x.league_id = ? ORDER BY x.at DESC, x.id DESC""", (league_id,))


def add_log(league_id, user_id, action, message, now):
    db.query("INSERT INTO league_log (league_id, at, user_id, action, message) VALUES (?, ?, ?, ?, ?)",
             (league_id, now, user_id, action, message))


def drafted(league_id):
    """How many picks the finished draft had, how many teams, and when the last one was made. None before that."""
    return db.one("""SELECT COUNT(*) AS picks, COUNT(DISTINCT s.team_id) AS teams, MAX(s.made_ms) AS last_ms
                     FROM drafts d JOIN draft_selections s ON s.league_id = d.league_id AND s.draft_id = d.id
                     WHERE d.league_id = ? AND d.kind = 'real' AND d.status = 'complete'
                     GROUP BY d.id""", (league_id,))


# ── Closing ──────────────────────────────────────────────────────────────────

def days_to_score(league_id):
    return db.one("SELECT COUNT(*) AS number FROM scores_due WHERE league_id = ?", (league_id,))["number"]


def cancel_what_is_open(league_id, now):
    """Moves and offers that can no longer happen."""
    db.query("""UPDATE roster_moves SET status = 'cancelled', reason = 'The season is over', resolved_at = ?
                WHERE league_id = ? AND status IN ('queued', 'waiting')""", (now, league_id))
    db.query("""UPDATE trades SET status = 'withdrawn', reason = 'The season is over', resolved_at = ?
                WHERE league_id = ? AND status IN ('offered', 'accepted')""", (now, league_id))


def winner_of_the_final(league_id):
    row = db.one("""SELECT winner_team_id FROM matchups
                    WHERE league_id = ? AND kind = 'playoff' AND bracket = 'main' AND next_matchup_id IS NULL
                    ORDER BY round_no DESC LIMIT 1""", (league_id,))
    return row["winner_team_id"] if row else None
