"""Who plays whom, the results, the playoffs and the table. The pairs themselves come from schedule.py.

    draw(league_id)                   who plays whom, for the whole season
    draw_or_tell(league_id)           the same, where nothing may be stopped by it
    write_results(league_id, day)     a week is closed or corrected: results, playoffs and champion follow
    standings(league_id)              the table
    seats_in_doubt(league_id)         a correction changed the playoffs after a round had begun
    seat_again(league_id, user_id)    the commissioner puts that right

How the playoffs run. All matches are drawn at the start with only the seeds in them, "1st against 4th".
When the last regular week closes the teams are filled in, and the winner of each match goes to the next
one. The winner of the final is the champion. All of this happens inside write_results(), so it is one
step together with the closing of the week, and doing it twice changes nothing.
"""

import clock
from database import connection as db
from services import notify, rules, schedule


class MatchupError(Exception):
    """str(error) is a sentence for the commissioner."""


def _now():
    return clock.now_utc().strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Drawing the season ───────────────────────────────────────────────────────

def draw(league_id):
    """Fill the season's matchups from schedule.fixtures(), and the playoffs with only the seeds.

    The last weeks are the playoffs, one for each round. Call it when the draft is over, and again when the
    calendar or the number of playoff teams has changed: weeks that have begun stay as they are, and a week
    whose pairs are still right keeps them, so links to them go on working. Once the teams of the playoffs are
    known nothing changes any more. A running table has no matchups.
    """
    with db.transaction():
        season_rules = rules.for_day(league_id, "9999-12-31")
        if season_rules["season"]["format"] == "points":
            return
        if playoffs_are_set(league_id):
            _set_aside_weeks_after_the_final(league_id)
            return
        teams = [row["id"] for row in db.query("SELECT id FROM fantasy_teams WHERE league_id = ? ORDER BY id",
                                               (league_id,))]
        if len(teams) < 2:
            raise MatchupError("Matchups need at least two teams.")
        places = playoff_teams(season_rules, len(teams))
        _set_week_kinds(league_id, len(playoff_rounds(places)))
        _draw_regular_weeks(league_id, teams)
        _draw_playoffs(league_id, places)
        _play_on(league_id)                              # the regular weeks may all be closed already


def draw_or_tell(league_id):
    """draw() after the last pick of the draft and after a new fixture list. Those must not fail because of the
    matchups. If they can't be drawn yet, the commissioner is told why, once."""
    try:
        draw(league_id)
    except MatchupError as error:
        tell_once(league_id, "no_matchups", f"The matchups can't be drawn yet. {error}", f"/l/{league_id}/manage/weeks")


def playoffs_are_set(league_id):
    """Is at least one team of the playoffs known? From then on their number and their weeks stay as they are."""
    return any(match["home_team_id"] or match["away_team_id"] for match in _playoff_matches(league_id))


def playoff_teams(season_rules, teams):
    """How many teams reach the playoffs: 0 for none, and never more than there are."""
    if season_rules["season"]["format"] == "points":
        return 0
    return min(season_rules["playoffs"]["teams"], teams)


def playoff_rounds(places):
    """The names of the rounds for this many teams: ["Semi-finals", "Final"] for 3 or 4."""
    if places < 2:
        return []
    rounds = max(match["round"] for match in schedule.bracket(range(places)))
    return ["Quarter-finals", "Semi-finals", "Final"][-rounds:]


def _weeks(league_id):
    return db.query("SELECT * FROM fantasy_weeks WHERE league_id = ? ORDER BY week_no", (league_id,))


def _set_week_kinds(league_id, rounds):
    """The last weeks become playoff weeks. Weeks that have begun keep what they are."""
    weeks = _weeks(league_id)
    if not weeks:
        raise MatchupError("There are no weeks yet, so there is nothing to fill with matchups.")
    if len(weeks) <= rounds:
        raise MatchupError(f"The season has {len(weeks)} weeks and the playoffs alone need {rounds}. "
                           "Choose fewer playoff teams or add weeks.")
    for number, week in enumerate(weeks):
        kind = "playoff" if number >= len(weeks) - rounds else "regular"
        if kind != week["kind"] and not _has_begun(league_id, week):
            db.query("UPDATE fantasy_weeks SET kind = ? WHERE league_id = ? AND week_no = ?",
                     (kind, league_id, week["week_no"]))
            db.query("DELETE FROM matchups WHERE league_id = ? AND week_no = ? AND kind <> ?",
                     (league_id, week["week_no"], kind))


def _set_aside_weeks_after_the_final(league_id):
    """The pro season goes on longer than ours. Nobody plays in those weeks, so they must not count as regular
    weeks that are still open: the seeds would wait for them."""
    last = _playoff_matches(league_id)[-1]["week_no"]
    db.query("UPDATE fantasy_weeks SET kind = 'playoff' WHERE league_id = ? AND week_no > ? AND kind <> 'playoff'",
             (league_id, last))


def _draw_regular_weeks(league_id, teams):
    regular = [week for week in _weeks(league_id) if week["kind"] == "regular"]
    in_time = [week["week_no"] for week in regular if _in_time(league_id, week)]
    wanted = {week["week_no"]: [] for week in regular}   # a week that came too early stays empty
    for week_no, home, away in schedule.fixtures(teams, in_time):
        wanted[week_no].append((home, away))

    for week in regular:
        week_no = week["week_no"]
        stored = db.query("SELECT * FROM matchups WHERE league_id = ? AND week_no = ? AND kind = 'regular'",
                          (league_id, week_no))
        pairs = [(row["home_team_id"], row["away_team_id"]) for row in stored]
        if sorted(pairs) == sorted(wanted[week_no]) or any(row["is_final"] for row in stored):
            continue
        if stored and week_no in in_time and _has_begun(league_id, week):
            continue
        db.query("DELETE FROM matchups WHERE league_id = ? AND week_no = ? AND kind = 'regular'", (league_id, week_no))
        for home, away in wanted[week_no]:
            db.query("INSERT INTO matchups (league_id, week_no, home_team_id, away_team_id) VALUES (?, ?, ?, ?)",
                     (league_id, week_no, home, away))


def _in_time(league_id, week):
    """Did everybody have a roster before the first match of this week? A league that drafts in week 3 must
    not start with two weeks of 0 against 0. Before the draft: has the first match not started yet?"""
    drafted = db.one("SELECT MIN(from_date) AS day FROM roster_spots WHERE league_id = ?", (league_id,))["day"]
    first = _first_match(league_id, week)
    if first is None:
        # A week can lose its matches after it was drawn. It was played all the same, with 0 against 0. Without it
        # the rounds would move up, and everybody would get another opponent in the weeks to come.
        return week["finalised_at"] is None or _was_played(league_id, week)
    if drafted:
        return drafted <= first["match_date"]
    return not _match_started(first)


def _was_played(league_id, week):
    return db.one("SELECT 1 FROM matchups WHERE league_id = ? AND week_no = ? AND is_final = 1",
                  (league_id, week["week_no"])) is not None


def _first_match(league_id, week):
    """The first series of the week, or None if there is none yet."""
    return db.one("""SELECT s.* FROM league_competitions lc
                     JOIN pro_series s ON s.competition_id = lc.competition_id
                     WHERE lc.league_id = ? AND s.match_date BETWEEN ? AND ? AND s.state <> 'cancelled'
                     ORDER BY s.match_date, s.starts_at LIMIT 1""", (league_id, week["starts_on"], week["ends_on"]))


def _match_started(series):
    if series["state"] in ("live", "finished"):
        return True
    return series["starts_at"] is not None and series["starts_at"] <= _now()


def _has_begun(league_id, week):
    """Rosters are locked, or the first series has started. From then on nobody gets another opponent.
    That is later than Monday morning: until the lock people can still make moves."""
    if week["finalised_at"] or (week["locks_at"] and week["locks_at"] <= _now()):
        return True
    first = _first_match(league_id, week)
    return first is not None and _match_started(first)


def _draw_playoffs(league_id, places):
    """Every match of every round, with the seeds and without teams. Nothing to do if they are there."""
    stored = _playoff_matches(league_id)
    weeks = [week["week_no"] for week in _weeks(league_id) if week["kind"] == "playoff"]
    matches = schedule.bracket(range(places)) if places >= 2 else []
    rounds = len(playoff_rounds(places))
    if len(weeks) != rounds:
        raise MatchupError(f"The playoffs need {rounds} weeks that have not begun, and there are {len(weeks)}.")
    # A knockout always has one match less than teams, so rounds and weeks say whether it is still the right one.
    wanted = [(match["round"], weeks[match["round"] - 1]) for match in matches]
    if sorted((match["round_no"], match["week_no"]) for match in stored) == sorted(wanted):
        return

    db.query("DELETE FROM matchups WHERE league_id = ? AND kind = 'playoff'", (league_id,))
    new_ids = {}
    for match in matches:
        row = db.one("""INSERT INTO matchups (league_id, week_no, kind, bracket, round_no, home_seed, away_seed)
                        VALUES (?, ?, 'playoff', 'main', ?, ?, ?) RETURNING id""",
                     (league_id, weeks[match["round"] - 1], match["round"], match["home_seed"], match["away_seed"]))
        new_ids[match["id"]] = row["id"]
    for match in matches:                                # now that every match has its number: where the winner goes
        db.query("UPDATE matchups SET next_matchup_id = ?, next_side = ? WHERE league_id = ? AND id = ?",
                 (new_ids.get(match["next"]), match["side"], league_id, new_ids[match["id"]]))


# ── Results ──────────────────────────────────────────────────────────────────

def write_results(league_id, day):
    """Points and winner for the closed week that contains `day`. Does nothing while the week is open.

    The playoffs follow in the same step: teams are filled in, winners go on, the champion is stored.
    """
    with db.transaction():
        week = db.one("""SELECT week_no FROM fantasy_weeks
                         WHERE league_id = ? AND ? BETWEEN starts_on AND ends_on AND finalised_at IS NOT NULL""",
                      (league_id, day))
        if not week:
            return
        _write_week(league_id, week["week_no"])
        _play_on(league_id)


def _write_week(league_id, week_no):
    rows = db.query("SELECT * FROM week_points WHERE league_id = ? AND week_no = ?", (league_id, week_no))
    points = {row["fantasy_team_id"]: row["points"] for row in rows}

    for matchup in db.query("""SELECT * FROM matchups
                               WHERE league_id = ? AND week_no = ?
                                 AND home_team_id IS NOT NULL AND away_team_id IS NOT NULL""",
                            (league_id, week_no)):
        home = round(points.get(matchup["home_team_id"], 0), 2)
        away = round(points.get(matchup["away_team_id"], 0), 2)
        winner = _winner(matchup, home, away)
        db.query("""UPDATE matchups SET home_points = ?, away_points = ?, winner_team_id = ?, is_final = 1
                    WHERE league_id = ? AND id = ?""", (home, away, winner, league_id, matchup["id"]))
        if matchup["is_final"] and winner != matchup["winner_team_id"]:
            _tell_result(league_id, matchup["id"], "Corrected result", key=None)        # it comes here once for each turn-round


def tell_results(league_id, week_no):
    """A message to every manager who had a match that week: who won, and the points. Once for each match."""
    for matchup in db.query("SELECT id FROM matchups WHERE league_id = ? AND week_no = ? AND is_final = 1", (league_id, week_no)):
        _tell_result(league_id, matchup["id"], "Final result", key=f"result:{matchup['id']}")


def _tell_result(league_id, matchup_id, what, key):
    """To both sides: "Final result, Week 3. You won against Smite Club, 210.4 to 180.0." The words fit every week,
    also one that is called Semi-finals or Final. key: see notify.send_once()."""
    matchup = db.one("SELECT * FROM matchups WHERE league_id = ? AND id = ?", (league_id, matchup_id))
    week = db.one("SELECT label FROM fantasy_weeks WHERE league_id = ? AND week_no = ?", (league_id, matchup["week_no"]))
    names = {row["id"]: row["name"] for row in db.query("SELECT * FROM fantasy_teams WHERE league_id = ?", (league_id,))}
    home, away = matchup["home_team_id"], matchup["away_team_id"]
    sides = [(home, matchup["home_points"], away, matchup["away_points"]),
             (away, matchup["away_points"], home, matchup["home_points"])]
    for team, points, other, other_points in sides:
        result = {None: "You drew", team: "You won"}.get(matchup["winner_team_id"], "You lost")
        text = f"{what}, {week['label']}. {result} against {names[other]}, {points:.1f} to {other_points:.1f}."
        notify.send_once(_managers_of(league_id, team), league_id, "week", text,
                         f"/l/{league_id}/week/{matchup['week_no']}/{matchup_id}", key)


def _managers_of(league_id, team_id):
    return [row["user_id"] for row in db.query(
        "SELECT user_id FROM league_members WHERE league_id = ? AND fantasy_team_id = ?", (league_id, team_id))]


def _winner(matchup, home, away):
    """The winning team, or None for a draw. In the playoffs a tie goes to the better seed."""
    if home > away:
        return matchup["home_team_id"]
    if away > home:
        return matchup["away_team_id"]
    if matchup["kind"] == "playoff":
        home_is_better = (matchup["home_seed"] or 0) <= (matchup["away_seed"] or 0)
        return matchup["home_team_id"] if home_is_better else matchup["away_team_id"]
    return None


# ── Playoffs ─────────────────────────────────────────────────────────────────
# A "seat" is one side of a playoff match: ("home" or "away") of a row in matchups.

def _play_on(league_id, by_hand=False):
    """Fill the seats of the playoffs as far as they are decided, round by round.

    A seat that is empty is filled at any time. One that holds another team is only changed while its
    round has not begun, or if the commissioner says so (by_hand). Otherwise the commissioner is told.
    """
    for round_no in sorted({match["round_no"] for match in _playoff_matches(league_id)}):
        wrong = [seat for seat in _wrong_seats(league_id) if seat["round_no"] == round_no]
        free = [seat for seat in wrong if by_hand or seat["now"] is None or not seat["has_begun"]]
        _fill(league_id, free)
        # The week may be closed already, when an earlier one was closed late. Then this result follows now.
        for row in db.query("""SELECT DISTINCT m.week_no FROM matchups m
                               JOIN fantasy_weeks w ON w.league_id = m.league_id AND w.week_no = m.week_no
                               WHERE m.league_id = ? AND m.kind = 'playoff' AND m.round_no = ? AND m.is_final = 0
                                 AND w.finalised_at IS NOT NULL""", (league_id, round_no)):
            _write_week(league_id, row["week_no"])
            tell_results(league_id, row["week_no"])
    _store_champion(league_id)
    _tell_commissioner(league_id)


def _playoff_matches(league_id):
    """All of them, the first round first."""
    return db.query("""SELECT * FROM matchups WHERE league_id = ? AND kind = 'playoff' AND round_no IS NOT NULL
                       ORDER BY round_no, id""", (league_id,))


def _wrong_seats(league_id):
    """Seats that do not hold the team that belongs there:
    [{"matchup_id", "week_no", "round_no", "side", "now", "should_be", "seed", "has_begun"}]"""
    matches = _playoff_matches(league_id)
    if not matches:                                      # a new league may not even have rules yet
        return []
    winners = {(match["next_matchup_id"], match["next_side"]): match for match in matches if match["is_final"]}
    fed = {(match["next_matchup_id"], match["next_side"]) for match in matches}
    seeds = _seeds(league_id)
    # The seeds belong together. Once the first round has begun, one of them cannot move without the others.
    used = {match["week_no"] for match in matches}
    begun = {week["week_no"]: _has_begun(league_id, week) for week in _weeks(league_id) if week["week_no"] in used}
    seeds_fixed = begun[matches[0]["week_no"]]

    wrong = []
    for match in matches:
        for side in ("home", "away"):
            if (match["id"], side) in fed:               # the winner of an earlier match comes here
                earlier = winners.get((match["id"], side))
                if not earlier:
                    continue
                team = earlier["winner_team_id"]
                seed = earlier["home_seed"] if team == earlier["home_team_id"] else earlier["away_seed"]
                has_begun = begun[match["week_no"]]
            else:                                        # a place in the table comes here
                seed = match[side + "_seed"]
                if not seed or seed > len(seeds):
                    continue
                team, has_begun = seeds[seed - 1], seeds_fixed
            if match[side + "_team_id"] != team:
                wrong.append({"matchup_id": match["id"], "week_no": match["week_no"], "round_no": match["round_no"],
                              "side": side, "now": match[side + "_team_id"], "should_be": team, "seed": seed,
                              "has_begun": has_begun})
    return wrong


def _seeds(league_id):
    """The teams in the order of the table, once every regular week is closed. Before that nobody."""
    open_weeks = db.one("""SELECT COUNT(*) FROM fantasy_weeks
                           WHERE league_id = ? AND kind = 'regular' AND finalised_at IS NULL""", (league_id,))[0]
    return [] if open_weeks else [team["team_id"] for team in standings(league_id)]


def _fill(league_id, seats):
    """Put the right team in each of these seats. All are emptied first, because two teams may have to
    swap and nobody can sit in two places. A result that stood there is written again afterwards."""
    for seat in seats:
        db.query(f"""UPDATE matchups SET {seat["side"]}_team_id = NULL, {seat["side"]}_seed = ?,
                                         home_points = NULL, away_points = NULL, winner_team_id = NULL, is_final = 0
                     WHERE league_id = ? AND id = ?""", (seat["seed"], league_id, seat["matchup_id"]))
    for seat in seats:
        db.query(f"UPDATE matchups SET {seat['side']}_team_id = ? WHERE league_id = ? AND id = ?",
                 (seat["should_be"], league_id, seat["matchup_id"]))


def seats_in_doubt(league_id):
    """A correction changed who should have played, but that round had already begun. One dict per seat, as
    in _wrong_seats(). Nothing moves until the commissioner calls seat_again()."""
    return [seat for seat in _wrong_seats(league_id) if seat["now"] is not None and seat["has_begun"]]


def seat_again(league_id, user_id):
    """The commissioner puts the corrected teams into the playoffs, although that round has begun.
    Returns how many places changed."""
    with db.transaction():
        changed = len(seats_in_doubt(league_id))
        if changed:
            _play_on(league_id, by_hand=True)
            _log(league_id, user_id, "playoffs_corrected", "The playoffs were changed after a corrected result.")
    return changed


def _tell_commissioner(league_id):
    """Once for each change, however often the results are written."""
    names = {row["id"]: row["name"] for row in db.query("SELECT * FROM fantasy_teams WHERE league_id = ?", (league_id,))}
    for seat in seats_in_doubt(league_id):
        text = (f"A corrected result changed the playoffs after round {seat['round_no']} had begun: "
                f"{names[seat['should_be']]} should be playing instead of {names[seat['now']]}. "
                "The commissioner decides on the Fixtures page.")
        tell_once(league_id, "playoffs_in_doubt", text, f"/l/{league_id}/fixtures")


def tell_once(league_id, action, text, url):
    """A message to the commissioner, and a line in the history. Not again if the same line is there already."""
    if db.one("SELECT 1 FROM league_log WHERE league_id = ? AND action = ? AND message = ?", (league_id, action, text)):
        return
    _log(league_id, None, action, text)
    people = [row["user_id"] for row in db.query(
        "SELECT user_id FROM league_members WHERE league_id = ? AND role = 'commissioner'", (league_id,))]
    notify.send(people, league_id, "playoffs", text, url)


def _log(league_id, user_id, action, message):
    db.query("INSERT INTO league_log (league_id, at, user_id, action, message) VALUES (?, ?, ?, ?, ?)",
             (league_id, _now(), user_id, action, message))


# ── The champion ─────────────────────────────────────────────────────────────

def _store_champion(league_id):
    """Written as soon as it is known, and again if a correction changes it. The league stays open for
    corrections until the commissioner closes it."""
    champion = _champion(league_id)
    db.query("UPDATE leagues SET champion_team_id = ? WHERE id = ? AND champion_team_id IS NOT ?",
             (champion, league_id, champion))


def _champion(league_id):
    """The winner of the final. Without playoffs the top of the table once the season is over.
    None while it is not decided, or if two teams are exactly level at the top."""
    final = [match for match in _playoff_matches(league_id) if not match["next_matchup_id"]]
    if final:
        return final[-1]["winner_team_id"]
    if not season_is_over(league_id):
        return None
    if playoff_teams(rules.for_day(league_id, "9999-12-31"), 99):
        return None                                      # there will be playoffs, only not in the calendar yet
    leaders = [team for team in standings(league_id) if team["place"] == 1]
    return leaders[0]["team_id"] if len(leaders) == 1 else None


def season_is_over(league_id):
    """Every week is closed, and the competition has no more days after the last one."""
    calendar = db.one("""SELECT COUNT(*) AS weeks, SUM(finalised_at IS NULL) AS still_open, MAX(ends_on) AS last_day
                         FROM fantasy_weeks WHERE league_id = ?""", (league_id,))
    if not calendar["weeks"] or calendar["still_open"]:
        return False
    more = db.one("""SELECT 1 FROM league_competitions lc
                     JOIN competitions c ON c.id = lc.competition_id
                     LEFT JOIN pro_series s ON s.competition_id = c.id AND s.state <> 'cancelled'
                     WHERE lc.league_id = ? AND (c.ends_on > ? OR s.match_date > ?)""",
                  (league_id, calendar["last_day"], calendar["last_day"]))
    return not more


# ── The table ────────────────────────────────────────────────────────────────

def standings(league_id):
    """The table, best team first. One dict per team:
    team_id, name, place, won, drawn, lost, points, against, win_share, per_week

    Running table: by points, and the points of a running week count at once. Matchups: by share of
    matchups won (a draw is half a win), then by points per matchup, so a team that has had its bye is
    not punished for playing one fewer. Points are then only those of closed matchups: a table after week 5
    must not show points of week 6, and what a team scored in its bye week helps nobody.
    `place` is the same for teams that are level.
    """
    return _table(league_id)


def standings_if(league_id, week_no, expected, winner=None):
    """The same table as it would stand if this open week ended with these points: {team_id: points}.
    winner = a team that wins its matchup whatever the points say, for "win and you go 2nd"."""
    return _table(league_id, week_no, expected, winner)


def _table(league_id, if_week=None, expected=None, if_winner=None):
    by_points = rules.for_day(league_id, "9999-12-31")["season"]["format"] == "points"
    points = _points(league_id, if_week) if by_points else {}
    results = db.query("SELECT * FROM matchups WHERE league_id = ? AND kind = 'regular' AND is_final = 1", (league_id,))
    if if_week and by_points:
        for team_id, more in expected.items():
            points[team_id] = points.get(team_id, 0) + more
    elif if_week:
        results += _expected_results(league_id, if_week, expected, if_winner)

    table = {}
    for team in db.query("SELECT id, name FROM fantasy_teams WHERE league_id = ?", (league_id,)):
        table[team["id"]] = {"team_id": team["id"], "name": team["name"], "place": 0, "won": 0, "drawn": 0, "lost": 0,
                             "points": round(points.get(team["id"], 0), 2), "against": 0.0, "win_share": 0, "per_week": 0}
    if not by_points:
        _add_results(table, results)
    return _in_order(table.values(), by_points)


def _points(league_id, without_week):
    """{team_id: points of the whole season}, for a running table."""
    rows = db.query("""SELECT fantasy_team_id, SUM(points) AS total FROM week_points
                       WHERE league_id = ? AND week_no IS NOT ? GROUP BY fantasy_team_id""", (league_id, without_week))
    return {row["fantasy_team_id"]: row["total"] for row in rows}


def _expected_results(league_id, week_no, expected, if_winner):
    """The matchups of an open week as if they had ended with the expected points."""
    results = []
    for row in db.query("""SELECT * FROM matchups WHERE league_id = ? AND week_no = ? AND kind = 'regular'
                             AND is_final = 0""", (league_id, week_no)):
        matchup = dict(row)
        matchup["home_points"] = expected.get(matchup["home_team_id"], 0)
        matchup["away_points"] = expected.get(matchup["away_team_id"], 0)
        matchup["winner_team_id"] = _winner(matchup, matchup["home_points"], matchup["away_points"])
        if if_winner in (matchup["home_team_id"], matchup["away_team_id"]):
            matchup["winner_team_id"] = if_winner
        results.append(matchup)
    return results


def _add_results(table, results):
    scored = dict.fromkeys(table, 0.0)                   # points in matchups only, so not in a bye week
    for m in results:
        home, away = (m["home_team_id"], m["home_points"]), (m["away_team_id"], m["away_points"])
        for (team_id, points), (_, other_points) in ((home, away), (away, home)):
            if m["winner_team_id"] is None:
                table[team_id]["drawn"] += 1
            elif m["winner_team_id"] == team_id:
                table[team_id]["won"] += 1
            else:
                table[team_id]["lost"] += 1
            scored[team_id] += points
            table[team_id]["against"] = round(table[team_id]["against"] + other_points, 2)

    for team_id, team in table.items():
        team["points"] = round(scored[team_id], 2)
        played = team["won"] + team["drawn"] + team["lost"]
        if played:
            team["win_share"] = round((team["won"] + team["drawn"] / 2) / played, 4)
            team["per_week"] = round(scored[team_id] / played, 6)      # not 2: 300.01 against 300.00 is not level


def _in_order(teams, by_points):
    """Sorted, and with their places. Teams that are exactly level share a place, and stand by name."""
    def worth(team):
        return (team["points"],) if by_points else (team["win_share"], team["per_week"])

    teams = sorted(teams, key=lambda team: team["name"])
    teams = sorted(teams, key=worth, reverse=True)       # sorting twice keeps the names in order within a place
    for number, team in enumerate(teams, 1):
        level = number > 1 and worth(team) == worth(teams[number - 2])
        team["place"] = teams[number - 2]["place"] if level else number
    return teams
