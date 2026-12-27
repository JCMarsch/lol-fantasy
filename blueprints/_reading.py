"""What the pages This week, Table, Fixtures and Pro matches have in common: the season of this league as the
person who is signed in sees it, times in their own zone, and the small cards of a matchup."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import g

import clock
from database import screens
from helpers import day, kit, looks, utc_text, when
from services import headlines, matchups, week_facts


def my_season():
    """The whole season, read once for this page. Your own team is called "You"."""
    return week_facts.season(g.league["id"], now(), g.team["id"] if g.team else None)


def now():
    return utc_text(clock.now_utc())


# ── Times ────────────────────────────────────────────────────────────────────

def local_time(moment):
    """UTC text as a time in the zone of the person who is looking."""
    read = datetime.strptime(moment, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return read.astimezone(ZoneInfo(g.user["time_zone"]))


def soon(moment):
    """"Sat 09:00" if it is less than six days away, and with the date if a weekday alone could be mistaken."""
    if not moment:
        return ""
    away = abs(local_time(moment) - clock.now_utc())
    return f"{local_time(moment):%a %H:%M}" if away < timedelta(days=6) else when(moment)


def clock_time(moment):
    return f"{local_time(moment):%H:%M}" if moment else ""


def soon_today(moment):
    """Only the time if it is today: "15:02"."""
    is_today = local_time(moment).date() == local_time(now()).date()
    return f"{local_time(moment):%H:%M}" if is_today else soon(moment)


def day_and_time(match):
    """("Sat", "09:00") for the two lines of a list. The date instead of the weekday if it is further away."""
    if not match["starts_at"]:
        return day(match["match_date"]), ""
    start = local_time(match["starts_at"])
    near = abs(start - clock.now_utc()) < timedelta(days=6)
    return f"{start:%a}" if near else f"{start.day} {start:%b}", f"{start:%H:%M}"


def card_time(match):
    """"Sat 09:00" for the one line that a card has for a match, or "23 May 09:00" if it is further away."""
    return " ".join(part for part in day_and_time(match) if part)


def reader_day(match):
    """The day of a match for this reader: an evening in Seoul can be a morning in London, or the day before in
    Los Angeles. Without a start time it is the day where it is played."""
    return str(local_time(match["starts_at"]).date()) if match["starts_at"] else match["match_date"]


# ── Matchups ─────────────────────────────────────────────────────────────────

def figure(state):
    """Which number is the main one: the projection until something has been played, then the points."""
    return "projected" if state in week_facts.BEFORE else "points"


def nothing_known(week):
    """True before a week of which no matches are known. Everybody is projected 0.0 then, and the pages leave that out."""
    return week["state"] in week_facts.BEFORE and not week["matches"]


def winner_side(matchup, left):
    """"ours", "theirs" or None, as services/headlines.py wants it. "ours" is the left side."""
    if matchup["winner_team_id"] is None:
        return None
    return "ours" if matchup["winner_team_id"] == left["team_id"] else "theirs"


def is_last_match(season, matchup):
    """The final of the playoffs. In the season of 2026 there were two matchups that led nowhere, so it has to
    be in the last round as well."""
    rounds = len(matchups.playoff_rounds(season["places"]))
    return matchup["kind"] == "playoff" and not matchup["next_matchup_id"] and matchup["round_no"] == rounds


def said(season, week, matchup, left, right):
    """The headline of one matchup."""
    return headlines.matchup(week["state"], left, right, winner_side(matchup, left),
                             matchup["kind"] == "playoff", is_last_match(season, matchup))


def bout(season, week, everybody, matchup):
    """One matchup as a small card, or None while one of the teams is not known."""
    left, right = week_facts.both_sides(season, week, everybody, matchup)
    if not left or not right:
        return None
    key = figure(week["state"])
    pair = week_facts.widest(left, right, key)
    card = {"id": matchup["id"], "week_no": week["week_no"], "text": said(season, week, matchup, left, right),
            "slot": pair[0]["slot"] if pair else "", "sides": [], "nothing_known": nothing_known(week)}
    for number, one in enumerate((left, right)):
        card["sides"].append({"kit": kit(one["team_id"]), "who": one["who"], "team": one["team"], "points": one[key],
                              "item": pair[number]["players"][-1]["item"] if pair else None})
    return card


def progress(week, short=False):
    """"6 of 10 series counted, updated 15:02". short, where there is little room: "6 of 10 series, 15:02"."""
    total, counted = len(week["matches"]), len(week["counted"])
    if not total:
        return "No matches known yet"
    if week["state"] in week_facts.BEFORE:
        return f"{total} series to play"
    if counted == total:
        return f"All {total} series counted"
    fetched = screens.results_fetched_at(g.league["id"])
    looked = soon_today(fetched) if fetched else ""
    if short:
        return f"{counted} of {total} series{', ' + looked if looked else ''}"
    return f"{counted} of {total} series counted{', updated ' + looked if looked else ''}"


def face(team_id):
    """The champion that a team's best player plays most, for the strip at the top of a page. "" if there is none."""
    best = screens.best_players(g.league["id"]).get(team_id)
    look = looks().get(best)
    return (look["champion"] if look else "") or ""
