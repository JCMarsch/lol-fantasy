"""The fixture list of lolesports.com, Riot's own site: start times and series results.

It has no statistics and no line-ups. It serves a window of matches at a time, so it is never
treated as the complete schedule, and it cannot cancel a match.

Which matches belong to a competition: the competition's lolesports league id, between its first
and last day. It has no labels of its own.
"""

import os
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import requests

from integrations import base

SCHEDULE_URL = "https://esports-api.lolesports.com/persisted/gw/getSchedule"

# Not a secret: the public key that the lolesports.com website itself sends with every request.
API_KEY = os.environ.get("LOLESPORTS_API_KEY", "0TvQnueqKa5mxJntVWt0w4LpLfEkrV1Ta8rQBb9Z")

PAUSE_SECONDS = 1
MOST_PAGES = 10                          # in each direction

STATES = {"completed": "finished", "inProgress": "live", "unstarted": "scheduled"}


class Lolesports:
    name = "lolesports"

    def fetch(self, competition, labels, games=True):
        if not competition["lolesports_league_id"] or not competition["starts_on"]:
            raise base.SourceError("Give the competition its lolesports league id and first day first.")
        first = competition["starts_on"]
        last = competition["ends_on"] or str(date.fromisoformat(first) + timedelta(days=366))

        batch = base.Batch()
        seen = set()
        for event in _events(competition["lolesports_league_id"], first, last):
            series = _series_from(event)
            if series and series.key not in seen and first <= _local_day(series, competition["time_zone"]) <= last:
                seen.add(series.key)
                batch.series.append(series)
        return batch


def _local_day(series, zone):
    """The day where the match is played. An evening in Los Angeles is already the next day in UTC."""
    if not series.starts_at:
        return ""
    return str(datetime.fromisoformat(series.starts_at.replace("Z", "+00:00")).astimezone(ZoneInfo(zone)).date())


def _events(league_id, first, last):
    """All events around the competition's dates, page by page, older and newer."""
    # The pages are in UTC and the dates are local, so look one day further on both sides.
    first = str(date.fromisoformat(first) - timedelta(days=1))
    last = str(date.fromisoformat(last) + timedelta(days=1))
    start = _page(league_id, None)
    events = list(start.get("events") or [])
    for direction, wanted in (("older", lambda days: min(days) >= first),
                              ("newer", lambda days: max(days) <= last)):
        page = start
        for _ in range(MOST_PAGES):
            token = (page.get("pages") or {}).get(direction)
            days = [(event.get("startTime") or "")[:10] for event in page.get("events") or []]
            if not token or not days or not wanted(days):
                break
            page = _page(league_id, token)
            events += page.get("events") or []
    return events


def _page(league_id, token):
    params = {"hl": "en-US", "leagueId": league_id}
    if token:
        params["pageToken"] = token
    time.sleep(PAUSE_SECONDS)
    try:
        response = requests.get(SCHEDULE_URL, params=params, headers={"x-api-key": API_KEY}, timeout=15)
        response.raise_for_status()
        return response.json()["data"]["schedule"]
    except (requests.RequestException, ValueError, KeyError, TypeError) as error:
        raise base.SourceError(f"lolesports could not be read: {error}")


def _series_from(event):
    """A Series, or None if the event is not a match (a show, say)."""
    match = event.get("match") or {}
    teams = match.get("teams") or []
    if event.get("type") != "match" or not match.get("id") or len(teams) != 2:
        return None
    names = [(team.get("name") or "").strip() for team in teams]
    names = [None if name in ("", "TBD") else name for name in names]
    wins = [base.whole_number((team.get("result") or {}).get("gameWins")) or 0 for team in teams]
    return base.Series(
        key=str(match["id"]), label=None, team_a=names[0], team_b=names[1],
        starts_at=base.moment(event.get("startTime")),
        best_of=base.whole_number((match.get("strategy") or {}).get("count")),
        wins_a=wins[0], wins_b=wins[1], state=STATES.get(event.get("state"), "scheduled"),
        stage=event.get("blockName") or "", lolesports_id=str(match["id"]))
