"""Which days make a week, when rosters lock, and when a week is over.

A week that has started never moves. Later weeks follow the fixture list until they start, so a
season can begin before all its dates are known.

`now` is always UTC text such as 2027-04-06T22:00:00Z. Days are text such as 2027-04-06. Written
like this, text sorts in the order of time, so < and > work.
"""

from datetime import date, datetime, timedelta, timezone

import helpers
from database import connection as db
from services import matchups, rules
from services.rosters import match_date


class WeekError(Exception):
    """str(error) is a sentence for the commissioner."""


class WeekWithoutMatches(WeekError):
    """A week has lost all its matches, but people are drawn to play each other in it. The commissioner says on
    the Weeks page what happens to it, see set_days()."""


# ── Small helpers ────────────────────────────────────────────────────────────

def _to_time(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _to_text(moment):
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _add_days(day, days):
    return str(date.fromisoformat(day) + timedelta(days=days))


def _today(league_id, now):
    """Today where the matches are played."""
    zones = db.query("""SELECT c.time_zone FROM league_competitions lc
                        JOIN competitions c ON c.id = lc.competition_id
                        WHERE lc.league_id = ?""", (league_id,))
    return max(match_date(now, row["time_zone"]) for row in zones)


def _all_weeks(league_id):
    return db.query("SELECT * FROM fantasy_weeks WHERE league_id = ? ORDER BY week_no", (league_id,))


# ── Building weeks from the fixture list ─────────────────────────────────────

def refresh(league_id, now):
    """Make the weeks match the fixtures. Safe to repeat. Returns how many weeks came from fixtures.

    Used for the first build, for a new fixture list and for a postponed match. Weeks that have
    started stay as they are. So do the dates of weeks the commissioner typed (by_hand = 1); such a
    week only gets another number if weeks are added or removed before it.
    """
    with db.transaction():
        started, typed, moving, periods = _plan(league_id, now)
        lost = _lost_their_matches(league_id, moving, periods)
        if lost:
            others = " and ".join(week["label"] for week in lost[1:])
            raise WeekWithoutMatches(f"{lost[0]['label']} has matchups but no matches any more. "
                                     + (f"The same goes for {others}. " if others else "")
                                     + "The commissioner has to decide.")

        # The new calendar: (first day, last day, label, existing row or None). The first moving week
        # takes the first period, and so on. Its matchups stay with it.
        calendar = [_as_it_is(w) for w in typed]
        for i, (first, last, label) in enumerate(periods):
            calendar.append((first, last, label, moving[i] if i < len(moving) else None))
        calendar.sort(key=lambda entry: entry[0])

        first_number = max((w["week_no"] for w in started), default=0) + 1
        _write_calendar(league_id, calendar, first_number, leftover=moving[len(periods):])
        set_locks(league_id, now, squeeze=True)
    return len(periods)


def _plan(league_id, now):
    """(weeks that have started, weeks that were typed, weeks that follow the fixtures, the periods for those)"""
    today = _today(league_id, now)
    weeks = _all_weeks(league_id)
    started = [w for w in weeks if _has_started(w, today, now)]
    typed = [w for w in weeks if w["by_hand"] and w not in started]
    moving = [w for w in weeks if w not in started and w not in typed]
    if not has_fixtures(league_id):                      # nothing to follow yet, so the stand-ins stay, see add_stand_ins()
        typed, moving = typed + moving, []
    periods = _periods(_open_fixtures(league_id, started, typed, today, now), started + typed)
    return started, typed, moving, periods


def _as_it_is(week):
    """A line of the calendar for a week that keeps its days. "Week 8" is only its number, so it gets a new one
    if the number changes. Any other name stays."""
    label = "" if week["label"] == f"Week {week['week_no']}" else week["label"]
    return week["starts_on"], week["ends_on"], label, week


def _has_started(week, today, now):
    is_locked = week["locks_at"] is not None and week["locks_at"] <= now
    return week["starts_on"] <= today or is_locked or week["finalised_at"] is not None


def _open_fixtures(league_id, started, typed, today, now):
    """Series that still need a week: not in a typed week, and after the weeks that have started."""
    series = db.query("""SELECT s.match_date, s.stage, s.starts_at, s.state, c.kind
                         FROM league_competitions lc
                         JOIN competitions c ON c.id = lc.competition_id
                         JOIN pro_series s ON s.competition_id = c.id
                         WHERE lc.league_id = ? AND s.state <> 'cancelled'
                         ORDER BY s.match_date""", (league_id,))
    if not started and not typed and not _all_weeks(league_id):
        return series                                    # the first build takes everything
    if not started:
        # A league that was made in the middle of a season starts with a later week (leagues.drop_begun_weeks).
        # The week that had begun without it must not come back through its last matches.
        begun = {_period_of(s) for s in series
                 if s["state"] in ("live", "finished") or (s["starts_at"] and s["starts_at"] <= now)}
        series = [s for s in series if _period_of(s) not in begun]
    last_started = max((w["ends_on"] for w in started), default="")
    return [s for s in series
            if s["match_date"] > last_started and s["match_date"] >= today
            and not any(w["starts_on"] <= s["match_date"] <= w["ends_on"] for w in typed)]


def _period_of(series):
    """What makes a week: the stage of an international event, or the Monday before the match."""
    if series["kind"] == "international":
        return series["stage"]
    day = date.fromisoformat(series["match_date"])
    return str(day - timedelta(days=day.weekday()))


def _periods(series, taken):
    """[(first day, last day, label)]: Monday to Sunday, or one per stage for an international event.
    `taken` = weeks that already have their days. A period next to one of them is cut short."""
    stages, normal_weeks = {}, {}                        # stage or Monday -> its match days
    for s in series:
        kind = stages if s["kind"] == "international" else normal_weeks
        kind.setdefault(_period_of(s), []).append(s["match_date"])

    periods = [(min(days), max(days), stage) for stage, days in stages.items()]
    for monday, days in normal_weeks.items():
        first, last = _cut_short(monday, _add_days(monday, 6), days, taken)
        periods.append((first, last, ""))                # its label is "Week 3", once the number is known
    periods.sort()

    everything = sorted(periods + [(w["starts_on"], w["ends_on"], w["label"]) for w in taken])
    for (_, end, a), (start, _, b) in zip(everything, everything[1:]):
        if start <= end:
            raise WeekError(f"{a or 'One week'} and {b or 'the next'} overlap. Set these weeks by hand.")
    return periods


def _cut_short(first, last, match_days, taken):
    for week in taken:
        if first <= week["ends_on"] < min(match_days):
            first = _add_days(week["ends_on"], 1)
        if max(match_days) < week["starts_on"] <= last:
            last = _add_days(week["starts_on"], -1)
    return first, last


def _lost_their_matches(league_id, moving, periods):
    """The season got shorter: there are more weeks than periods. A week without matches can go, but not if people
    were to play in it. Then these are the weeks that somebody has to decide about. Empty = all is well."""
    leftover = moving[len(periods):]
    if not any(_has_matchups(league_id, week) for week in leftover):
        return []
    # The weeks too many are the last ones, but the hole can be earlier. That is the week people understand.
    return [week for week in moving if not _has_matches(league_id, week)] or leftover


def _has_matchups(league_id, week):
    return db.one("SELECT 1 FROM matchups WHERE league_id = ? AND week_no = ?", (league_id, week["week_no"])) is not None


def _has_matches(league_id, week):
    return db.one("""SELECT 1 FROM league_competitions lc JOIN pro_series s ON s.competition_id = lc.competition_id
                     WHERE lc.league_id = ? AND s.match_date BETWEEN ? AND ? AND s.state <> 'cancelled'""",
                  (league_id, week["starts_on"], week["ends_on"])) is not None


def _write_calendar(league_id, calendar, first_number, leftover):
    for week in leftover:
        db.query("DELETE FROM fantasy_weeks WHERE league_id = ? AND week_no = ?", (league_id, week["week_no"]))

    # A matchup points at its week by number. Check those links at the end, not after each step.
    db.query("PRAGMA defer_foreign_keys = ON")
    # Step aside first (number + 1000, dates far away), so that no two weeks collide on the way.
    for *_, week in calendar:
        if week:
            aside = week["week_no"] + 1000
            _move_week(league_id, week["week_no"], aside, week["label"], f"9000-{aside}", f"9000-{aside}")

    for number, (first, last, label, week) in enumerate(calendar, first_number):
        label = label or f"Week {number}"
        if week:
            _move_week(league_id, week["week_no"] + 1000, number, label, first, last)
        else:
            db.query("INSERT INTO fantasy_weeks (league_id, week_no, label, starts_on, ends_on) VALUES (?, ?, ?, ?, ?)",
                     (league_id, number, label, first, last))


def _move_week(league_id, old_number, new_number, label, first, last):
    db.query("""UPDATE fantasy_weeks
                SET week_no = ?, label = ?, starts_on = ?, ends_on = ?, locks_at = NULL, unlocks_at = NULL
                WHERE league_id = ? AND week_no = ?""", (new_number, label, first, last, league_id, old_number))
    db.query("UPDATE matchups SET week_no = ? WHERE league_id = ? AND week_no = ?",
             (new_number, league_id, old_number))


def add(league_id, label, starts_on, ends_on, now):
    """The commissioner types a week before its fixtures are known, always after the last one."""
    if ends_on < starts_on:
        raise WeekError("The last day is before the first day.")
    with db.transaction():
        last = db.one("SELECT MAX(week_no) AS number, MAX(ends_on) AS day FROM fantasy_weeks WHERE league_id = ?",
                      (league_id,))
        if last["day"] and starts_on <= last["day"]:
            raise WeekError(f"The last week ends on {last['day']}. Start after that.")
        db.query("""INSERT INTO fantasy_weeks (league_id, week_no, label, starts_on, ends_on, by_hand)
                    VALUES (?, ?, ?, ?, ?, 1)""",
                 (league_id, (last["number"] or 0) + 1, label, starts_on, ends_on))
        set_locks(league_id, now)


def has_fixtures(league_id):
    """Is there any match at all? Cancelled ones count: a list that was called off is not one that has yet to come."""
    return db.one("""SELECT 1 FROM league_competitions lc JOIN pro_series s ON s.competition_id = lc.competition_id
                     WHERE lc.league_id = ?""", (league_id,)) is not None


def add_stand_ins(league_id, monday, number):
    """Weeks from this Monday on for a league whose fixtures aren't published yet, so that it can be tried out.
    They are not typed ones (by_hand = 0): once there are fixtures, they follow them like all other weeks."""
    with db.transaction():
        if has_fixtures(league_id) or _all_weeks(league_id):
            raise WeekError("There are weeks or fixtures already.")
        for week_no in range(1, number + 1):
            first = _add_days(monday, 7 * (week_no - 1))
            db.query("INSERT INTO fantasy_weeks (league_id, week_no, label, starts_on, ends_on) VALUES (?, ?, ?, ?, ?)",
                     (league_id, week_no, f"Week {week_no}", first, _add_days(first, 6)))


# ── A week that has lost its matches ─────────────────────────────────────────

def undecided(league_id, now):
    """The weeks for which refresh() waits until the commissioner has decided. Usually none.

    Nobody has to answer in time: once such a week begins it stays as it is, like every week that has begun."""
    with db.reading():
        try:
            _, _, moving, periods = _plan(league_id, now)
        except WeekError:                                # something else is wrong, and refresh() says what
            return []
        return _lost_their_matches(league_id, moving, periods)


def can_get_new_days(league_id, now):
    """The numbers of the weeks whose days the commissioner may choose: those that are undecided, and typed ones
    that have no matches yet, so that a decision can still be changed."""
    today = _today(league_id, now)
    typed = [w for w in _all_weeks(league_id)
             if w["by_hand"] and not _has_started(w, today, now) and not _has_matches(league_id, w)]
    return {week["week_no"] for week in typed + undecided(league_id, now)}


def set_days(league_id, week_no, seen_from, new_days, now):
    """The commissioner decides about such a week. new_days = (first, last), or None if it keeps the days it has.
    From then on it is a typed week, which the fixture list leaves alone. Its matchups stay with it, and the weeks
    are numbered again in the order of their days. Returns the row as it was.

    seen_from = the first day this week had on the page. Meanwhile the numbers can have changed.
    """
    with db.transaction():
        weeks = _all_weeks(league_id)
        week = next((w for w in weeks if w["week_no"] == week_no and w["starts_on"] == seen_from), None)
        is_kept_already = week is not None and week["by_hand"] and not new_days          # a second click on Save
        if week is None or is_kept_already or week_no not in can_get_new_days(league_id, now):
            raise WeekError("The weeks have changed since you opened this page. Look again.")
        first, last = new_days or (week["starts_on"], week["ends_on"])
        if new_days:
            _check_new_days(league_id, weeks, week, first, last, now)

        today = _today(league_id, now)
        started = [w for w in weeks if _has_started(w, today, now)]
        calendar = [_as_it_is(w) for w in weeks if w not in started and w is not week]
        calendar.append((first, last, _as_it_is(week)[2], week))
        calendar.sort(key=lambda entry: entry[0])
        _write_calendar(league_id, calendar, max((w["week_no"] for w in started), default=0) + 1, leftover=[])
        db.query("UPDATE fantasy_weeks SET by_hand = 1 WHERE league_id = ? AND starts_on = ?", (league_id, first))
        set_locks(league_id, now, squeeze=True)
    return week


def _check_new_days(league_id, weeks, week, first, last, now):
    if last < first:
        raise WeekError("The last day is before the first day.")
    if first <= _today(league_id, now):
        raise WeekError("The new days have to start after today.")
    others = [w for w in weeks if w is not week]
    for other in others:
        if first <= other["ends_on"] and other["starts_on"] <= last:
            raise WeekError(f"{other['label']} is from {helpers.day(other['starts_on'])} to "
                            f"{helpers.day(other['ends_on'])}. Choose days that no other week has.")
    # The rounds of the playoffs have to be played in their order.
    passes = [w["label"] for w in others if (w["starts_on"] < week["starts_on"]) != (w["starts_on"] < first)]
    if passes and matchups.playoffs_are_set(league_id):
        raise WeekError(f"The teams in the playoffs are known, so this week can't move past {passes[0]} any more.")


# ── Locks ────────────────────────────────────────────────────────────────────

def set_locks(league_id, now, squeeze=False):
    """Work out lock, unlock and claim run for every week that has not locked yet, from the rules
    and the fixtures of that week. Returns [(label, hours rosters are open before it)] for the form.

    Two weeks can never both be locked, because there would be no time left for moves. A form that
    asks for that is refused with a sentence (WeekError). When Riot moves a match nobody can be
    asked, so squeeze=True opens the earlier week sooner instead. Points stay right, because a move
    made after a series has started counts from the next day.
    """
    with db.transaction():
        weeks = _all_weeks(league_id)
        free = [w for w in weeks if not w["finalised_at"] and (w["locks_at"] is None or w["locks_at"] > now)]
        for w in free:
            _store_locks(league_id, w["week_no"], None, None, None)

        hours_open = []
        previous = None                                  # the latest week before this one that has a lock
        for w in weeks:
            if w not in free:
                if w["unlocks_at"]:
                    previous = {"week_no": w["week_no"], "lock": _to_time(w["locks_at"]),
                                "unlock": _to_time(w["unlocks_at"])}
                continue
            times = _lock_times(league_id, w)
            if times is None:
                continue
            lock, unlock, claims = times
            open_until = claims or lock
            if previous:
                if previous["unlock"] >= open_until:
                    if not squeeze:
                        raise WeekError(f"{w['label']} would lock before the week before it opens again. "
                                        "Use fewer hours.")
                    _unlock_sooner(league_id, previous, open_until)
                hours = (open_until - previous["unlock"]).total_seconds() / 3600
                hours_open.append((w["label"], round(hours, 1)))
            _store_locks(league_id, w["week_no"], lock, unlock, claims)
            if claims and _to_text(claims) > now:
                # A match moved after this week's claim run. The week gets a new run at the new time.
                db.query("UPDATE fantasy_weeks SET claims_done_at = NULL WHERE league_id = ? AND week_no = ?",
                         (league_id, w["week_no"]))
            previous = {"week_no": w["week_no"], "lock": lock, "unlock": unlock}
    return hours_open


def _lock_times(league_id, week):
    """(lock, unlock, claim run or None), or None if this week does not lock."""
    week_rules = rules.for_day(league_id, week["starts_on"])
    if week_rules["lock"]["mode"] == "day":
        return None
    series = db.one("""SELECT MIN(s.starts_at) AS first, MAX(s.starts_at) AS last
                       FROM league_competitions lc JOIN pro_series s ON s.competition_id = lc.competition_id
                       WHERE lc.league_id = ? AND s.match_date BETWEEN ? AND ? AND s.state <> 'cancelled'""",
                    (league_id, week["starts_on"], week["ends_on"]))
    if not series["first"]:
        return None                                      # no start times yet: open until they are known
    lock = _to_time(series["first"]) - timedelta(hours=week_rules["lock"]["hours_before"])
    unlock = _to_time(series["last"]) + timedelta(hours=week_rules["lock"]["hours_after"])
    claims = None
    if week_rules["waivers"]["mode"] == "weekly_run":
        claims = lock - timedelta(hours=week_rules["waivers"]["hours_before_lock"])
    return lock, unlock, claims


def _unlock_sooner(league_id, week, open_until):
    """Open `week` an hour before the next one needs it, but never within an hour of its own lock."""
    week["unlock"] = max(open_until - timedelta(hours=1), week["lock"] + timedelta(hours=1))
    db.query("UPDATE fantasy_weeks SET unlocks_at = ? WHERE league_id = ? AND week_no = ?",
             (_to_text(week["unlock"]), league_id, week["week_no"]))


def _store_locks(league_id, week_no, lock, unlock, claims):
    times = [_to_text(moment) if moment else None for moment in (lock, unlock, claims)]
    db.query("UPDATE fantasy_weeks SET locks_at = ?, unlocks_at = ?, claims_at = ? WHERE league_id = ? AND week_no = ?",
             (*times, league_id, week_no))


# ── Closing a week ───────────────────────────────────────────────────────────

def missing(league_id, week_no):
    """What a week is still waiting for, as a list of sentences. Empty = it can close."""
    out = []
    for s in db.query("""
            SELECT s.*, a.short_name AS name_a, b.short_name AS name_b,
                   (SELECT COUNT(*) FROM pro_games g WHERE g.series_id = s.id) AS stored
            FROM fantasy_weeks w
            JOIN league_competitions lc ON lc.league_id = w.league_id
            JOIN pro_series s ON s.competition_id = lc.competition_id
                             AND s.match_date BETWEEN w.starts_on AND w.ends_on
            LEFT JOIN pro_teams a ON a.id = s.team_a_id
            LEFT JOIN pro_teams b ON b.id = s.team_b_id
            WHERE w.league_id = ? AND w.week_no = ? AND s.state <> 'cancelled'
            ORDER BY s.match_date, s.id""", (league_id, week_no)):
        name = f"{s['name_a'] or '?'} v {s['name_b'] or '?'} ({s['match_date']})"
        played = s["wins_a"] + s["wins_b"]
        if s["state"] != "finished":
            out.append(f"{name} has not finished")
        elif s["stored"] < played:
            out.append(f"{name}: {s['stored']} of {played} games have stats")

    for row in db.query("""SELECT q.match_date FROM fantasy_weeks w
                           JOIN scores_due q ON q.league_id = w.league_id
                                            AND q.match_date BETWEEN w.starts_on AND w.ends_on
                           WHERE w.league_id = ? AND w.week_no = ?""", (league_id, week_no)):
        out.append(f"{row['match_date']} still has to be scored")
    return out


def close(league_id, week_no, now, user_id=None):
    """Close a week and write its results. Returns True if it did.

    The job calls this without a user, and then nothing may be missing. With a user it means "close
    anyway": the log says what was missing. Points that arrive later still count and still correct
    the result, so there is no way to reopen a week and no need for one.
    """
    with db.transaction():
        week = db.one("SELECT * FROM fantasy_weeks WHERE league_id = ? AND week_no = ?", (league_id, week_no))
        if week is None:
            raise WeekError("There is no such week.")
        if week["finalised_at"]:
            return False
        if week["ends_on"] >= _today(league_id, now):
            raise WeekError("This week is not over yet.")
        gaps = missing(league_id, week_no)
        if gaps and user_id is None:
            return False
        db.query("UPDATE fantasy_weeks SET finalised_at = ? WHERE league_id = ? AND week_no = ?",
                 (now, league_id, week_no))
        matchups.write_results(league_id, week["starts_on"])
        matchups.tell_results(league_id, week_no)
        if gaps:
            db.query("""INSERT INTO league_log (league_id, at, user_id, action, message)
                        VALUES (?, ?, ?, 'week_closed', ?)""",
                     (league_id, now, user_id, f"{week['label']} closed early. Missing: " + "; ".join(gaps)))
    return True


def close_due(league_id, now):
    """For the job: close every week that is over and complete. Safe to run at any time."""
    for week in db.query("""SELECT week_no FROM fantasy_weeks
                            WHERE league_id = ? AND finalised_at IS NULL AND ends_on < ?
                            ORDER BY week_no""", (league_id, _today(league_id, now))):
        close(league_id, week["week_no"], now)


def word(week_state, is_locked):
    """The state as people read it. A week that comes later is not "Open" while the week before it still keeps rosters
    locked: nobody can change anything yet."""
    return "Upcoming" if week_state == "open" and is_locked else week_state.capitalize()


def state(week, now, today, first_start=None):
    """One word for the page: open, locked, in play, provisional or final.
    first_start = when the first series of the week begins."""
    if week["finalised_at"]:
        return "final"
    if today > week["ends_on"]:
        return "provisional"
    if first_start and now >= first_start:
        return "in play"
    if week["locks_at"] and week["locks_at"] <= now:
        return "locked"
    return "open"
