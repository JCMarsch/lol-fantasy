"""A site that looks like a real one, for tests and for looking at pages.

    League 1  The Rift Regulars, 2026. Finished, with playoffs and a champion.
    League 2  The Rift Regulars, 2027. Eight teams, five weeks played, week 6 in play.
    League 3  New League. Just made: one commissioner, no teams, no weeks.

Every result and statistic is made up, and the same every time. Names of pro players and teams are real, so
that pictures can be found for them.

Two moments, as in the agreed design:
    "friday"    Fri 14 May 2027, 18:40 in London. Six of the ten matches of week 6 are in. Rosters are locked.
    "tuesday"   Tue 11 May 2027, 19:00 in London. Week 6 has not begun, rosters lock at 23:00, claims run at 21:00.

Use the fixtures `season` and `season_tuesday` in conftest.py. People have the same numbers as in website.py:
2 (Alex) runs league 2 and plays in it, 3 to 9 play in it, 90 is in leagues 1 and 2 without a team, 91 is in
no league, 92 runs league 3 and 1 is the site admin. Alex has fantasy team 200 (100 last year), user 3 has 201,
and so on. The trade, the queued move and the draft of league 2 have number 2000, its matchups start at 2000.

To look at it in a browser: python -m tests.season_2027 some-new-file.db
"""

import json
import random
import sys
from datetime import date, timedelta

from database import connection as db
from services import rosters, rules, schedule, scoring, weeks

NOW = {"friday": "2027-05-14T17:40:00Z", "tuesday": "2027-05-11T18:00:00Z"}
FINISHED, RUNNING, EMPTY = 1, 2, 3

# ── The people ───────────────────────────────────────────────────────────────

MANAGERS = ["Alex", "Priya", "Tom", "Meera", "Jordan", "Sam", "Beth", "Callum"]
TEAM_NAMES = ["Baron Nashor's Accountants", "Faker It Till You Make It", "Gank Me Later",
              "Elder Drake Appreciation Society", "Chovy Wan Kenobi", "0/10 Powerspike", "Ward and Peace", "Smite Club"]
OTHERS = {1: "Site admin", 90: "Watcher", 91: "Stranger", 92: "Newcomer"}

# ── The pro teams: name, short name, how strong, and their Top, Jungle, Mid, ADC, Support ──

PRO_TEAMS = [
    ("T1", "T1", 0.50, "Zeus Oner Faker Peyz Keria"),
    ("Gen.G", "GEN", 0.78, "Siwoo Sharvel Chovy Ruler Cloud"),
    ("Hanwha Life Esports", "HLE", 0.62, "Kiin Canyon Zeka Gumayusi Career"),
    ("Dplus KIA", "DK", 0.55, "Doran Kanavi ShowMaker Smash Delight"),
    ("KT Rolster", "KT", 0.52, "PerfecT Raptor Bdd Taeyoon Kellin"),
    ("Nongshim RedForce", "NS", 0.46, "Kingen Pyosik Calix Deft Andil"),
    ("DN SOOPers", "DNS", 0.35, "DuDu Cuzz Ucal deokdam Bluffing"),
    ("BNK FearX", "BFX", 0.33, "Thanatos Vincenzo VicLa Noah Quantum"),
    ("Kiwoom DRX", "KRX", 0.60, "Haetae Lucid Scout Viper Duro"),
    ("HANJIN BRION", "BRO", 0.44, "Casting GIDEON Roamer Teddy Namgung"),
]

CHAMPIONS = {
    "Top": ["Gnar", "Jayce", "Sion", "Rumble", "K'Sante", "Renekton", "Ambessa"],
    "Jungle": ["Nocturne", "Xin Zhao", "Vi", "Pantheon", "Lee Sin", "Wukong", "Jarvan IV"],
    "Mid": ["Anivia", "Annie", "Aurora", "Viktor", "Ryze", "Azir", "Orianna", "Ahri"],
    "ADC": ["Jhin", "Ashe", "Yunara", "Ezreal", "Corki", "Varus", "Lucian"],
    "Support": ["Milio", "Alistar", "Seraphine", "Bard", "Nautilus", "Lulu", "Karma", "Neeko"],
}

# A usual game: share of the team's kills, share of its deaths, share of the kills he helps with, CS.
USUAL = {"Top": (.20, .22, .45, 265), "Jungle": (.17, .21, .68, 195), "Mid": (.25, .17, .60, 285),
         "ADC": (.32, .16, .55, 310), "Support": (.06, .24, .76, 35)}

# ── Who was drafted, in the order of MANAGERS: Top, Jungle, Mid, ADC, Support, pro team ──

DRAFTED = ["Doran Kanavi Calix Ruler Bluffing|Gen.G", "Zeus Raptor Faker Deft Cloud|Kiwoom DRX",
           "DuDu Oner Zeka deokdam Duro|Hanwha Life Esports", "Thanatos Canyon Scout Smash Career|Nongshim RedForce",
           "Kiin Sharvel Chovy Teddy Delight|DN SOOPers", "Siwoo Pyosik VicLa Peyz Keria|T1",
           "PerfecT Lucid Bdd Gumayusi Kellin|KT Rolster", "Kingen Cuzz ShowMaker Viper Andil|Dplus KIA"]

ROSTER = rules.SHAPES["Five roles and a pro team"]


def build(path, moment="friday"):
    """Make the file and fill it. DATABASE_PATH has to point at it already."""
    db.create(str(path))
    now = NOW[moment]
    rnd = random.Random(2418)
    with db.transaction():
        _people()
        _pro_teams()
        # 18 rounds in 9 weeks, two matches a day from Wednesday to Sunday.
        _pro_season(1, 2026, "2026-04-01", 9, "2027-01-01", rnd)
        _pro_season(2, 2027, "2027-04-07", 9, now, rnd)

        _league(FINISHED, 2026, 1, "2026-03-28T18:00:00Z")
        _draft(FINISHED, "2026-03-28T19:00:00Z", DRAFTED[3:] + DRAFTED[:3])
        _calendar(FINISHED, "2026-03-28T19:00:00Z")
        _score_and_close(FINISHED, 7, "2026-06-10T00:00:00Z")
        _playoffs(FINISHED)

        _league(RUNNING, 2027, 2, "2027-03-20T18:00:00Z")
        _draft(RUNNING, "2027-04-03T19:20:00Z", DRAFTED)
        _calendar(RUNNING, "2027-04-03T19:20:00Z")
        _moves_and_trades()
        _score_and_close(RUNNING, 5, "2027-05-09T23:00:00Z")
        if moment == "friday":
            _score(RUNNING, 6)
        _what_is_going_on(moment)

        _empty_league()


# ── The pro world ────────────────────────────────────────────────────────────

def _people():
    # Imported here and not at the top: website.py is only needed for the password of the test people.
    from tests.website import add_person
    for number, name in list(enumerate(MANAGERS, 2)) + list(OTHERS.items()):
        add_person(number, name)
    db.query("UPDATE users SET is_site_admin = 1 WHERE id = 1")


def _pro_teams():
    for team_id, (name, short, _, line_up) in enumerate(PRO_TEAMS, 1):
        db.query("INSERT INTO pro_teams (id, name, short_name) VALUES (?, ?, ?)", (team_id, name, short))
        for place, player in enumerate(line_up.split()):
            db.query("INSERT INTO players (id, name) VALUES (?, ?)", (team_id * 10 + place, player))


def _pro_season(competition_id, year, first_day, number_of_weeks, now, rnd):
    db.query("""INSERT INTO competitions (id, code, year, split, name, region, time_zone, starts_on, ends_on, dates_confirmed)
                VALUES (?, 'LCK', ?, 'Rounds 1-2', ?, 'Korea', 'Asia/Seoul', ?, ?, 1)""",
             (competition_id, year, f"LCK {year} Rounds 1-2", first_day,
              _days_later(first_day, 7 * number_of_weeks - 3)))
    for team_id in range(1, len(PRO_TEAMS) + 1):
        db.query("INSERT INTO competition_teams (competition_id, pro_team_id) VALUES (?, ?)", (competition_id, team_id))
        for place, role in enumerate(rules.ROLES):
            db.query("INSERT INTO competition_players (competition_id, player_id, pro_team_id, role) VALUES (?, ?, ?, ?)",
                     (competition_id, team_id * 10 + place, team_id, role))

    rounds = schedule.round_robin(range(1, len(PRO_TEAMS) + 1)) * 2
    for week_no in range(number_of_weeks):
        for number, (a, b) in enumerate(rounds[2 * week_no] + rounds[2 * week_no + 1]):
            day = _days_later(first_day, 7 * week_no + number // 2)
            starts_at = f"{day}T{'08' if number % 2 == 0 else '10'}:00:00Z"
            series_id = _new_id("""INSERT INTO pro_series (competition_id, team_a_id, team_b_id, starts_at, match_date, stage)
                                   VALUES (?, ?, ?, ?, ?, ?)""", (competition_id, a, b, starts_at, day, f"Week {week_no + 1}"))
            if starts_at < now:
                _play(series_id, a, b, rnd)


def _play(series_id, a, b, rnd):
    """A best of 3 with every statistic."""
    wins = {a: 0, b: 0}
    chance = PRO_TEAMS[a - 1][2] / (PRO_TEAMS[a - 1][2] + PRO_TEAMS[b - 1][2])
    while max(wins.values()) < 2:
        winner, loser = (a, b) if rnd.random() < chance else (b, a)
        wins[winner] += 1
        game_no = sum(wins.values())
        minutes = rnd.uniform(25, 40)
        game_id = _new_id("""INSERT INTO pro_games (series_id, game_no, source, source_game_id, minutes)
                             VALUES (?, ?, 'test', ?, ?)""", (series_id, game_no, f"{series_id}-{game_no}", round(minutes, 1)))
        kills = {winner: rnd.randint(13, 24), loser: rnd.choice([0] + list(range(2, 15)))}
        for team, other in ((winner, loser), (loser, winner)):
            _team_lines(game_id, team, kills[team], kills[other], team == winner, minutes, rnd)
    db.query("UPDATE pro_series SET state = 'finished', wins_a = ?, wins_b = ? WHERE id = ?", (wins[a], wins[b], series_id))


def _team_lines(game_id, team_id, kills, deaths, won, minutes, rnd):
    """The five players share the kills and deaths of their team."""
    kill_shares = rnd.choices(rules.ROLES, [USUAL[role][0] for role in rules.ROLES], k=kills)
    death_shares = rnd.choices(rules.ROLES, [USUAL[role][1] for role in rules.ROLES], k=deaths)
    for place, role in enumerate(rules.ROLES):
        own = kill_shares.count(role)
        assists = sum(rnd.random() < USUAL[role][2] for _ in range(kills - own))
        cs = int(USUAL[role][3] * minutes / 32 * rnd.uniform(.88, 1.12))
        favourite = (team_id * 3 + place) % len(CHAMPIONS[role])
        champion = CHAMPIONS[role][favourite if rnd.random() < .4 else rnd.randrange(len(CHAMPIONS[role]))]
        db.query("""INSERT INTO player_games (game_id, player_id, pro_team_id, champion, kills, deaths, assists, cs, win)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                 (game_id, team_id * 10 + place, team_id, champion, own, death_shares.count(role), assists, cs, int(won)))
    db.query("INSERT INTO team_games (game_id, pro_team_id, win, deaths, barons, dragons) VALUES (?, ?, ?, ?, ?, ?)",
             (game_id, team_id, int(won), deaths, rnd.choice([1, 1, 2]) if won else rnd.choice([0, 0, 0, 1]),
              rnd.randint(2, 4) if won else rnd.randint(0, 2)))


# ── The fantasy leagues ──────────────────────────────────────────────────────

def _league(league_id, year, competition_id, created_at):
    db.query("""INSERT INTO leagues (id, name, season_label, status, max_teams, previous_league_id, created_by, created_at)
                VALUES (?, 'The Rift Regulars', ?, 'drafting', 8, ?, 2, ?)""",
             (league_id, f"LCK {year} Rounds 1-2", FINISHED if league_id == RUNNING else None, created_at))
    db.query("INSERT INTO league_competitions (league_id, competition_id, position) VALUES (?, ?, 1)", (league_id, competition_id))
    _set_rules(league_id)
    for number, name in enumerate(TEAM_NAMES):
        team_id = league_id * 100 + number
        db.query("INSERT INTO fantasy_teams (id, league_id, name) VALUES (?, ?, ?)", (team_id, league_id, name))
        _join(league_id, number + 2, "manager" if number else "commissioner", team_id, created_at)
    _join(league_id, 90, "manager", None, created_at)


def _set_rules(league_id):
    league_rules = rules.make("Usual", season={"roster": ROSTER}, trades={"veto_votes": 4, "deadline_week": 7})
    db.query("INSERT INTO league_rules (league_id, applies_from, rules_json) VALUES (?, '0001-01-01', ?)",
             (league_id, json.dumps(league_rules)))


def _join(league_id, user_id, role, team_id, joined_at):
    db.query("""INSERT INTO league_members (league_id, user_id, role, fantasy_team_id, joined_at)
                VALUES (?, ?, ?, ?, ?)""", (league_id, user_id, role, team_id, joined_at))


def _draft(league_id, now, picks_of_team):
    """A finished snake draft, as services/draft.py leaves it behind, and the rosters that follow from it."""
    draft_id = league_id * 1000
    teams = [league_id * 100 + number for number in range(len(MANAGERS))]
    wanted = {}
    for number, (team_id, text) in enumerate(zip(teams, picks_of_team)):
        players, pro_team = text.split("|")
        picks = [player(name) for name in players.split()] + [pro_team_item(pro_team)]
        wanted[team_id] = picks[number % 6:] + picks[:number % 6]          # not everybody starts with a top

    setup = {"slots": ROSTER, "draft": rules.for_day(league_id, now)["draft"], "points": {}}
    db.query("""INSERT INTO drafts (id, league_id, status, scheduled_at, pick_seconds, turn_no, setup_json, created_by)
                VALUES (?, ?, 'complete', ?, 90, ?, ?, 2)""",
             (draft_id, league_id, now, len(teams) * len(ROSTER), json.dumps(setup)))
    for seat, team_id in enumerate(teams, 1):
        db.query("INSERT INTO draft_teams (league_id, draft_id, team_id, seat, ready) VALUES (?, ?, ?, ?, 1)",
                 (league_id, draft_id, team_id, seat))

    turn = 0
    for round_no in range(1, len(ROSTER) + 1):
        for team_id in teams if round_no % 2 else reversed(teams):
            turn += 1
            kind, number = wanted[team_id][round_no - 1]
            db.query("INSERT INTO draft_turns (league_id, draft_id, turn_no, round_no, team_id) VALUES (?, ?, ?, ?, ?)",
                     (league_id, draft_id, turn, round_no, team_id))
            db.query("""INSERT INTO draft_selections (league_id, draft_id, turn_no, team_id, player_id, pro_team_id, role,
                                                      source, made_by, made_ms, token)
                        VALUES (?, ?, ?, ?, ?, ?, ?, 'manual', ?, ?, ?)""",
                     (league_id, draft_id, turn, team_id, number if kind == "player" else None,
                      number if kind == "team" else None, "Team" if kind == "team" else rules.ROLES[number % 10],
                      team_id % 100 + 2, turn * 40_000, f"turn-{turn}"))
    rosters.finish_draft(league_id, draft_id, ROSTER, now)


def _calendar(league_id, now):
    """Nine weeks from the fixture list, and seven rounds of matchups. Weeks 8 and 9 are the playoffs."""
    weeks.refresh(league_id, now)
    db.query("UPDATE fantasy_weeks SET kind = 'playoff', label = 'Semi-finals' WHERE league_id = ? AND week_no = 8", (league_id,))
    db.query("UPDATE fantasy_weeks SET kind = 'playoff', label = 'Final' WHERE league_id = ? AND week_no = 9", (league_id,))
    teams = [league_id * 100 + number for number in range(len(MANAGERS))]
    for number, (week_no, home, away) in enumerate(schedule.fixtures(teams, range(1, 8))):
        db.query("INSERT INTO matchups (id, league_id, week_no, home_team_id, away_team_id) VALUES (?, ?, ?, ?, ?)",
                 (league_id * 1000 + number, league_id, week_no, home, away))


def _score(league_id, week_no):
    week = db.one("SELECT * FROM fantasy_weeks WHERE league_id = ? AND week_no = ?", (league_id, week_no))
    for days in range(2, 7):                             # Wednesday to Sunday
        scoring.score_day(league_id, _days_later(week["starts_on"], days))


def _score_and_close(league_id, last_week, now):
    for week_no in range(1, last_week + 1):
        _score(league_id, week_no)
        weeks.close(league_id, week_no, now)


def _playoffs(league_id):
    """Best four of the table: first against fourth, second against third."""
    from services import matchups
    seeds = [team["team_id"] for team in matchups.standings(league_id)[:4]]
    final = _new_id("INSERT INTO matchups (id, league_id, week_no, kind, bracket, round_no) VALUES (1030, ?, 9, 'playoff', 'main', 2)",
                    (league_id,))
    for side, (home, away) in zip(("home", "away"), ((1, 4), (2, 3))):
        db.query("""INSERT INTO matchups (league_id, week_no, kind, home_team_id, away_team_id, bracket, round_no,
                                          home_seed, away_seed, next_matchup_id, next_side)
                    VALUES (?, 8, 'playoff', ?, ?, 'main', 1, ?, ?, ?, ?)""",
                 (league_id, seeds[home - 1], seeds[away - 1], home, away, final, side))
    _score(league_id, 8)
    weeks.close(league_id, 8, "2026-06-10T00:00:00Z")
    winners = [row["winner_team_id"] for row in db.query(
        "SELECT winner_team_id FROM matchups WHERE league_id = ? AND week_no = 8 ORDER BY next_side DESC", (league_id,))]
    db.query("UPDATE matchups SET home_team_id = ?, away_team_id = ?, home_seed = ?, away_seed = ? WHERE league_id = ? AND id = ?",
             (*winners, *[seeds.index(team) + 1 for team in winners], league_id, final))
    _score(league_id, 9)
    weeks.close(league_id, 9, "2026-06-10T00:00:00Z")
    champion = db.one("SELECT winner_team_id FROM matchups WHERE league_id = ? AND id = ?", (league_id, final))[0]
    db.query("UPDATE leagues SET status = 'complete', completed_at = '2026-06-10T00:00:00Z', champion_team_id = ? WHERE id = ?",
             (champion, league_id))


# ── What happened in league 2 ────────────────────────────────────────────────

def _moves_and_trades():
    _move(204, "Noah", "Teddy", "add", "2027-04-18T21:40:00Z", "2027-04-19")
    _move(205, "Ucal", "VicLa", "claim", "2027-04-27T20:00:00Z", "2027-04-28")
    _move(202, "Quantum", "Duro", "add", "2027-05-10T08:32:00Z", "2027-05-10")
    _trade(2001, 207, 203, ["Viper"], ["Smash"], "completed", "Straight swap?", "2027-05-01T12:00:00Z", "2027-05-02T22:00:00Z")
    rosters.change(RUNNING, ROSTER, {207: ([player("Viper")], [player("Smash")]), 203: ([player("Smash")], [player("Viper")])},
                   "2027-05-03", "trade")


def _move(team_id, arrives, leaves, kind, at, first_day):
    rosters.change(RUNNING, ROSTER, {team_id: ([player(leaves)], [player(arrives)])}, first_day, kind)
    waiver_id = None
    if kind == "claim":
        waiver_id = _waiver(arrives, 206, "2027-04-26T09:00:00Z", at, "claimed")
        _move_row(200, kind, "Ucal", "Calix", waiver_id, "failed", "Somebody else had the earlier claim.", at)
    _waiver(leaves, team_id, at, "2027-05-11T20:00:00Z", "open" if leaves == "Duro" else "cleared")
    _move_row(team_id, kind, arrives, leaves, waiver_id, "done", None, at)


def _move_row(team_id, kind, arrives, leaves, waiver_id, status, reason, at, number=None):
    db.query("""INSERT INTO roster_moves (id, league_id, fantasy_team_id, kind, add_player_id, drop_player_id, waiver_id,
                                          status, reason, submitted_by, submitted_at, resolved_at)
                VALUES (?, 2, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
             (number, team_id, kind, player(arrives)[1], player(leaves)[1], waiver_id, status, reason, team_id - 198, at,
              None if status in ("queued", "waiting") else at))


def _waiver(name, dropped_by, dropped_at, clears_at, status):
    return _new_id("""INSERT INTO waivers (league_id, player_id, dropped_by_team_id, dropped_at, clears_at, status)
                      VALUES (2, ?, ?, ?, ?, ?)""", (player(name)[1], dropped_by, dropped_at, clears_at, status))


def _trade(trade_id, giver, receiver, gives, gets, status, note, offered_at, resolved_at=None):
    db.query("""INSERT INTO trades (id, league_id, from_team_id, to_team_id, status, note, offered_at, completes_at, resolved_at)
                VALUES (?, 2, ?, ?, ?, ?, ?, ?, ?)""",
             (trade_id, giver, receiver, status, note, offered_at, resolved_at, resolved_at))
    for team_id, given in ((giver, gives), (receiver, gets)):
        for name in given:
            db.query("INSERT INTO trade_items (league_id, trade_id, giver_id, player_id) VALUES (2, ?, ?, ?)",
                     (trade_id, team_id, player(name)[1]))


def _what_is_going_on(moment):
    """An offer to Alex, a player on waivers or a move that waits for the unlock, and some messages."""
    _trade(2000, 203, 200, ["Canyon", "Thanatos"], ["Kanavi", "Doran"], "offered",
           "Your top half for my top half. No refunds.", "2027-05-11T13:10:00Z")
    duro = db.one("SELECT id FROM waivers WHERE league_id = 2 AND player_id = ? AND status = 'open'", (player("Duro")[1],))["id"]
    if moment == "tuesday":
        _move_row(200, "claim", "Duro", "Bluffing", duro, "waiting", None, "2027-05-11T17:30:00Z", 2000)
        _move_row(206, "claim", "Duro", "Kellin", duro, "waiting", None, "2027-05-11T09:10:00Z")
    else:
        db.query("UPDATE waivers SET status = 'cleared' WHERE league_id = 2 AND id = ?", (duro,))
        db.query("UPDATE fantasy_weeks SET claims_done_at = claims_at WHERE league_id = 2 AND week_no = 6")
        _move_row(200, "add", "Duro", "Bluffing", None, "queued", None, "2027-05-13T19:00:00Z", 2000)
    # Worst first in the waiver order, as after week 5.
    from services import matchups
    for rank, team in enumerate(reversed(matchups.standings(RUNNING)), 1):
        db.query("UPDATE fantasy_teams SET waiver_rank = ? WHERE league_id = 2 AND id = ?", (rank, team["team_id"]))

    messages = [("Your claim failed: Sam got Ucal first. You still have Calix.", "2027-04-27T20:00:00Z", "2027-04-28T08:00:00Z"),
                ("Tom dropped Duro. They are on waivers until Tue 21:00.", "2027-05-10T08:32:00Z", None),
                ("Meera offered Canyon and Thanatos for Kanavi and Doran.", "2027-05-11T13:10:00Z", None)]
    for message, at, read_at in messages:
        db.query("INSERT INTO notifications (user_id, league_id, message, link, created_at, read_at) VALUES (2, 2, ?, ?, ?, ?)",
                 (message, "/l/2/trades/2000" if "offered" in message else None, at, read_at))
    db.query("""INSERT INTO league_log (league_id, at, user_id, action, message)
                VALUES (2, '2027-04-01T19:15:00Z', 2, 'rules', 'Roster changed: the Flex place is gone.')""")
    db.query("""INSERT INTO league_invites (token, league_id, created_by, expires_at, uses_left)
                VALUES ('Secret2-invite-token-long-enough', 2, 2, '2099-01-01T00:00:00Z', 5)""")
    db.query("""INSERT INTO job_runs (job, started_at, finished_at, status, detail)
                VALUES ('results', '2027-05-11T14:02:00Z', '2027-05-11T14:02:20Z', 'ok', '')""")
    db.query("INSERT INTO site_settings (key, value) VALUES ('updated:2', '2027-05-11T14:02:20Z')")


def _empty_league():
    db.query("""INSERT INTO leagues (id, name, season_label, max_teams, created_by, created_at)
                VALUES (3, 'New League', 'LCK 2027 Rounds 1-2', 8, 92, '2027-05-10T10:00:00Z')""")
    db.query("INSERT INTO league_competitions (league_id, competition_id, position) VALUES (3, 2, 1)")
    _set_rules(EMPTY)
    _join(EMPTY, 92, "commissioner", None, "2027-05-10T10:00:00Z")


# ── Small helpers ────────────────────────────────────────────────────────────

def player(name):
    return ("player", db.one("SELECT id FROM players WHERE name = ?", (name,))["id"])


def pro_team_item(name):
    return ("team", db.one("SELECT id FROM pro_teams WHERE name = ?", (name,))["id"])


def _days_later(day, days):
    return str(date.fromisoformat(day) + timedelta(days=days))


def _new_id(sql, args):
    db.query(sql, args)
    return db.one("SELECT last_insert_rowid()")[0]       # everything here is one transaction, so one connection


if __name__ == "__main__":
    import os
    os.environ["DATABASE_PATH"] = sys.argv[1]
    build(sys.argv[1], *sys.argv[2:])
    print(f"Made {sys.argv[1]}. Sign in as Alex with the password in tests/website.py.")
