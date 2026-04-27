"""
matchups.py — Weekly head-to-head matchup system.

Schedule: double round-robin for 6 teams (10 rounds × 3 matchups = 30 games).
Week number uses ISO week number (date.isocalendar()[1]).
"""

import math
from datetime import date, timedelta
from functools import cmp_to_key

import database as db


# ── Week helpers ──────────────────────────────────────────────────────────────

def get_current_week_number():
    return date.today().isocalendar()[1]


def week_date_range(week_number, year=None):
    """Returns (monday, sunday) date strings for the given ISO week number."""
    if year is None:
        year = date.today().year
    # ISO weeks start on Monday
    monday = date.fromisocalendar(year, week_number, 1)
    sunday = monday + timedelta(days=6)
    return str(monday), str(sunday)


# ── Schedule generation ───────────────────────────────────────────────────────

def _round_robin_pairs(teams):
    """
    Generate 5 rounds of round-robin pairings for 6 teams using the
    rotating-table algorithm. Returns list of rounds, each a list of (home, away).
    """
    n = len(teams)
    fixed = teams[0]
    rotating = list(teams[1:])
    rounds = []
    for _ in range(n - 1):
        round_pairs = [(fixed, rotating[0])]
        for i in range(1, n // 2):
            round_pairs.append((rotating[i], rotating[n - 1 - i]))
        rounds.append(round_pairs)
        rotating = [rotating[-1]] + rotating[:-1]  # rotate right
    return rounds


def generate_schedule(starting_week):
    """
    Generate a double round-robin schedule for all 6 fantasy teams.
    Rounds 1-5: first half (each pair plays once)
    Rounds 6-10: second half (home/away swapped)
    Assigns week_number = starting_week + round_index.
    Returns number of matchups created.
    """
    teams = [ft["id"] for ft in db.get_all_fantasy_teams()]
    if len(teams) < 2:
        return 0

    first_half        = _round_robin_pairs(teams)
    second_half_rounds = [[(away, home) for home, away in rnd] for rnd in first_half]
    all_rounds         = first_half + second_half_rounds
    count = 0
    for round_idx, round_pairs in enumerate(all_rounds):
        week = starting_week + round_idx
        for home_id, away_id in round_pairs:
            db.insert_matchup(week, home_id, away_id)
            count += 1
    return count


# ── Week score rollup ─────────────────────────────────────────────────────────

def update_week_scores(week_number):
    """
    Recompute total fantasy points per team for the given ISO week and
    upsert into week_scores.
    """
    year = date.today().year
    week_start, week_end = week_date_range(week_number, year)

    conn = db.get_db()
    rows = conn.execute(
        """
        SELECT fantasy_team_id, ROUND(COALESCE(SUM(points), 0), 2) AS total_points
        FROM fantasy_scores
        WHERE date BETWEEN ? AND ?
        GROUP BY fantasy_team_id
        """,
        (week_start, week_end),
    ).fetchall()
    conn.close()

    for r in rows:
        db.upsert_week_score(week_number, r["fantasy_team_id"], r["total_points"])


# ── Week finalization (Sunday midnight) ───────────────────────────────────────

def finalize_week(week_number):
    """
    Finalise all scheduled matchups for the given week.
    Sets scores, determines winner (None = draw), marks status='completed'.
    Also refreshes waiver priority based on updated W/L/D records.
    Returns number of matchups finalised.
    """
    update_week_scores(week_number)
    scores = db.get_week_scores(week_number)
    matchups = db.get_matchups_for_week(week_number)

    finalised = 0
    for m in matchups:
        if m["status"] == "completed":
            continue
        home_pts = scores.get(m["home_team_id"], 0.0)
        away_pts = scores.get(m["away_team_id"], 0.0)
        if home_pts > away_pts:
            winner_id = m["home_team_id"]
        elif away_pts > home_pts:
            winner_id = m["away_team_id"]
        else:
            winner_id = None  # draw
        db.finalize_matchup(m["id"], home_pts, away_pts, winner_id)
        finalised += 1

    if finalised:
        _refresh_waiver_priority_from_record()
        _auto_advance_playoff_round(week_number)

        # Notify both teams in each finalised matchup
        try:
            from integrations import notifications as notif
            for m in matchups:
                if m["status"] == "completed":
                    continue  # was already done before this call
                home_pts = scores.get(m["home_team_id"], 0.0)
                away_pts = scores.get(m["away_team_id"], 0.0)
                winner_id = (m["home_team_id"] if home_pts > away_pts
                             else m["away_team_id"] if away_pts > home_pts
                             else None)
                if winner_id == m["home_team_id"]:
                    result_home, result_away = "Win", "Loss"
                elif winner_id == m["away_team_id"]:
                    result_home, result_away = "Loss", "Win"
                else:
                    result_home = result_away = "Draw"
                home_rec = db.get_team_record(m["home_team_id"])
                away_rec = db.get_team_record(m["away_team_id"])
                msg_home = (f"Week {week_number} result vs {m['away_team_name']}: "
                            f"{result_home} ({home_pts:.1f}–{away_pts:.1f}). "
                            f"Record: {home_rec['wins']}W–{home_rec['losses']}L–{home_rec['draws']}D.")
                msg_away = (f"Week {week_number} result vs {m['home_team_name']}: "
                            f"{result_away} ({away_pts:.1f}–{home_pts:.1f}). "
                            f"Record: {away_rec['wins']}W–{away_rec['losses']}L–{away_rec['draws']}D.")
                notif.notify_team(m["home_team_id"], f"Week {week_number} Result", msg_home)
                notif.notify_team(m["away_team_id"], f"Week {week_number} Result", msg_away)
        except Exception:
            pass  # never let notifications break finalization

    return finalised


def _auto_advance_playoff_round(week_number):
    """Finalize any playoff matchups in week_number and auto-advance the bracket."""
    playoff_matchups = db.get_playoff_matchups_for_week(week_number)
    if not playoff_matchups:
        return

    scores = db.get_week_scores(week_number)
    rounds_advanced = set()
    for m in playoff_matchups:
        if m["status"] == "completed":
            continue
        home_pts = scores.get(m["home_team_id"], 0.0)
        away_pts = scores.get(m["away_team_id"], 0.0)
        if home_pts > away_pts:
            winner_id = m["home_team_id"]
        elif away_pts > home_pts:
            winner_id = m["away_team_id"]
        else:
            winner_id = m["home_team_id"]  # tiebreak: home wins
        db.finalize_matchup(m["id"], home_pts, away_pts, winner_id)
        rounds_advanced.add((m["bracket"], m["playoff_round"]))

    for bracket, rnd in rounds_advanced:
        round_matchups = db.get_playoff_matchups_for_round(bracket, rnd)
        if all(r["status"] == "completed" for r in round_matchups):
            try:
                advance_playoff_round(bracket, rnd)
            except Exception:
                pass


def _refresh_waiver_priority_from_record():
    """
    Update waiver priority so that the team with the worst W/L/D record
    gets rank 1 (highest priority).
    Tiebreak: fewer wins → higher priority; then fewer total fantasy points.
    """
    teams = db.get_all_fantasy_teams()
    scored = []
    for ft in teams:
        rec   = db.get_team_record(ft["id"])
        total = _team_total_points(ft["id"])
        scored.append((ft["id"], rec["wins"], rec["losses"], rec["draws"], total))

    # Sort: fewest wins first, then most losses, then fewest points (all ascending for worst-first)
    scored.sort(key=lambda x: (x[1], -x[2], x[4]))

    for rank, (team_id, *_) in enumerate(scored, start=1):
        db.upsert_waiver_priority(team_id, rank)


def _team_total_points(team_id):
    conn = db.get_db()
    row = conn.execute(
        "SELECT COALESCE(SUM(points), 0) AS total FROM fantasy_scores WHERE fantasy_team_id = ?",
        (team_id,),
    ).fetchone()
    conn.close()
    return row["total"]


# ── Power rankings ────────────────────────────────────────────────────────────

def calculate_power_rankings(week_number):
    """
    Compute and store power rankings for week_number.
    weighted_score = current_week * 0.6 + previous_week * 0.4
    Returns number of teams ranked.
    """
    from datetime import datetime, timezone

    current_scores  = db.get_week_scores(week_number)
    previous_scores = db.get_week_scores(week_number - 1) if week_number > 1 else {}
    prev_rankings   = {r["fantasy_team_id"]: r["rank"]
                       for r in db.get_power_rankings(week_number - 1)}

    teams = db.get_all_fantasy_teams()
    ranked = []
    for ft in teams:
        cur  = current_scores.get(ft["id"], 0.0)
        prev = previous_scores.get(ft["id"], 0.0)
        weighted = round(cur * 0.6 + prev * 0.4, 2) if prev else round(cur, 2)
        ranked.append((ft["id"], weighted))

    ranked.sort(key=lambda x: x[1], reverse=True)

    now_str = datetime.now(timezone.utc).isoformat()
    year = date.today().year

    for rank, (team_id, weighted) in enumerate(ranked, start=1):
        previous_rank = prev_rankings.get(team_id)
        blurb = _generate_blurb(team_id, week_number, year, db.get_fantasy_team(team_id)["team_name"])
        db.upsert_power_ranking(week_number, team_id, rank, weighted, previous_rank, blurb, now_str)

    return len(ranked)


def _generate_blurb(team_id, week_number, year, team_name):
    """Auto-generate a short blurb based on top/bottom scorer for the week."""
    week_start, week_end = week_date_range(week_number, year)
    conn = db.get_db()
    rows = conn.execute(
        """
        SELECT player_name, ROUND(SUM(points), 2) AS total
        FROM fantasy_scores
        WHERE fantasy_team_id = ? AND date BETWEEN ? AND ?
          AND player_name != ''
        GROUP BY player_name
        ORDER BY total DESC
        """,
        (team_id, week_start, week_end),
    ).fetchall()
    conn.close()

    if not rows:
        return f"{team_name} had no games this week."

    top    = rows[0]
    bottom = rows[-1] if len(rows) > 1 else None

    if top["total"] > 0:
        blurb = f"{team_name} led by {top['player_name']} with {top['total']} pts"
        if bottom and bottom["total"] <= 0:
            blurb += f", but {bottom['player_name']} struggled."
        else:
            blurb += "."
    else:
        blurb = f"Tough week for {team_name} — no standout performers."

    return blurb


# ── Schedule display helper ───────────────────────────────────────────────────

def get_schedule_grouped():
    """
    Returns matchups grouped by week_number as a list of (week_number, [matchup_rows]).
    Includes live week_scores for each matchup.
    """
    all_matchups = db.get_all_matchups()
    if not all_matchups:
        return []

    # Get all week scores indexed by (week_number, team_id)
    conn = db.get_db()
    ws_rows = conn.execute("SELECT week_number, fantasy_team_id, total_points FROM week_scores").fetchall()
    conn.close()
    ws = {(r["week_number"], r["fantasy_team_id"]): r["total_points"] for r in ws_rows}

    grouped = {}
    for m in all_matchups:
        wn = m["week_number"]
        if wn not in grouped:
            grouped[wn] = []
        # Attach live scores
        entry = dict(m)
        entry["live_home"] = ws.get((wn, m["home_team_id"]), 0.0)
        entry["live_away"] = ws.get((wn, m["away_team_id"]), 0.0)
        grouped[wn].append(entry)

    return sorted(grouped.items())


# ── Standings ranking with tiebreakers ───────────────────────────────────────

def rank_standings(rows):
    """
    Sort standings rows by:
      1. Win % (regular-season only) DESC
      2. Total season points DESC
      3. H2H wins vs the tied opponent DESC
      4. H2H points margin vs the tied opponent DESC
    """
    if not rows:
        return rows

    records = {row["id"]: db.get_team_record(row["id"]) for row in rows}

    def _win_pct(team_id):
        rec = records[team_id]
        total = rec["wins"] + rec["losses"] + rec["draws"]
        return rec["wins"] / total if total > 0 else 0.0

    def _compare(row_a, row_b):
        a_id, b_id = row_a["id"], row_b["id"]

        wp_a, wp_b = _win_pct(a_id), _win_pct(b_id)
        if abs(wp_a - wp_b) > 1e-9:
            return -1 if wp_a > wp_b else 1

        if abs(row_a["total_points"] - row_b["total_points"]) > 1e-9:
            return -1 if row_a["total_points"] > row_b["total_points"] else 1

        h2h = db.get_h2h_record(a_id, b_id)
        if h2h["wins_a"] != h2h["wins_b"]:
            return -1 if h2h["wins_a"] > h2h["wins_b"] else 1

        margin_a = h2h["pts_a"] - h2h["pts_b"]
        if abs(margin_a) > 1e-9:
            return -1 if margin_a > 0 else 1

        return 0

    return sorted(rows, key=cmp_to_key(_compare))


# ── Playoff bracket generation ────────────────────────────────────────────────

def generate_playoff_bracket(start_week, seeded_team_ids):
    """
    Generate Round 1 playoff matchups for upper + lower brackets.
    Upper bracket: top ceil(N/2) seeds. Lower bracket: remainder.
    Odd-sized brackets: top seed in each bracket gets a bye (skips round 1,
    inserted directly into round 2 when advance_playoff_round is called).

    Returns total matchups created.
    """
    n = len(seeded_team_ids)
    if n < 2:
        return 0
    half = math.ceil(n / 2)
    upper = seeded_team_ids[:half]
    lower = seeded_team_ids[half:]
    count = _gen_bracket_half(start_week, upper, "upper")
    count += _gen_bracket_half(start_week, lower, "lower")
    return count


def _gen_bracket_half(start_week, seeds, bracket):
    n = len(seeds)
    if n < 2:
        return 0
    count = 0
    if n % 2 == 1:
        # Top seed gets a bye — store it so advance_playoff_round can inject it
        db.set_league_settings({f"playoff_bye_{bracket}": str(seeds[0])})
        playing = seeds[1:]
        m = len(playing)
        pairs = [(playing[i], playing[m - 1 - i]) for i in range(m // 2)]
    else:
        pairs = [(seeds[i], seeds[n - 1 - i]) for i in range(n // 2)]

    for home_id, away_id in pairs:
        db.insert_playoff_matchup(start_week, home_id, away_id, bracket, 1)
        count += 1
    return count


def advance_playoff_round(bracket, round_number):
    """
    After all matchups in (bracket, round_number) are completed, generate
    the next round's matchups. Includes bye seeds on the bye → round 2 transition.

    Returns number of new matchups created, or 0 if this was the final round.
    Raises ValueError if any current-round match is unfinished.
    """
    current = sorted(
        db.get_playoff_matchups_for_round(bracket, round_number),
        key=lambda m: m["id"],
    )
    if not current:
        raise ValueError(f"No {bracket} bracket round {round_number} matchups found.")

    for m in current:
        if m["status"] != "completed":
            raise ValueError(
                f"Round {round_number} {bracket} bracket has unfinished matches — "
                "finalise the week first."
            )

    winners = []
    for m in current:
        winner = m["winner_team_id"] or m["home_team_id"]
        winners.append(winner)

    # Inject bye seed at front when advancing from round 1 → 2
    if round_number == 1:
        settings = db.get_league_settings()
        bye_key = f"playoff_bye_{bracket}"
        if settings.get(bye_key):
            winners.insert(0, int(settings[bye_key]))

    n = len(winners)
    if n < 2:
        return 0  # Final round completed

    # Pair: best vs worst within winners list
    next_week = current[0]["week_number"] + 1
    next_round = round_number + 1
    pairs = [(winners[i], winners[n - 1 - i]) for i in range(n // 2)]

    for home_id, away_id in pairs:
        db.insert_playoff_matchup(next_week, home_id, away_id, bracket, next_round)

    return len(pairs)
