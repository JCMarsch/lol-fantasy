"""LCK schedule fetcher + series-state helper.

Pulls the LCK schedule from the public lolesports API (same one powering
lolesports.com), persists series into the pro_schedule table, and exposes a
series-states-this-week helper used by the projection math in projections.py.

Falls back to a synthetic 2×BO3-per-team heuristic when the schedule table is
empty or stale, so the UI keeps rendering projections even if the API is
unreachable.
"""

import logging
from datetime import datetime, timedelta, timezone

import requests

import database as db
from services.projections import SeriesState
from integrations.team_aliases import to_oe_name

logger = logging.getLogger(__name__)

LCK_LEAGUE_ID = "98767991310872058"

_API_KEY = "0TvQnueqKa5mxJntVWt0w4LpLfEkrV1Ta8rQBb9Z"
_SCHEDULE_URL     = "https://esports-api.lolesports.com/persisted/gw/getSchedule"
_TOURNAMENTS_URL  = "https://esports-api.lolesports.com/persisted/gw/getTournamentsForLeague"
_STANDINGS_URL    = "https://esports-api.lolesports.com/persisted/gw/getStandings"
_TIMEOUT = 10
_STALE_AFTER_HOURS = 24
_DEFAULT_BO = 3

# {league_id: (tournament_id, fetched_at_datetime)} — re-resolved every 24h per process
_TOURNAMENT_CACHE: dict[str, tuple[str, datetime]] = {}
_TOURNAMENT_TTL_HOURS = 24


def fetch_lck_schedule() -> list[dict]:
    """Fetch and normalise upcoming/recent LCK matches.

    Returns a list of {match_id, start_time, state, team_a, team_b, best_of} dicts.
    Team names are mapped to Oracle's Elixir short names via team_aliases.to_oe_name.
    Retries once on transient failure; raises on the second failure.
    """
    headers = {"x-api-key": _API_KEY}
    params = {"hl": "en-US", "leagueId": LCK_LEAGUE_ID}
    data = None
    for attempt in (1, 2):
        try:
            resp = requests.get(_SCHEDULE_URL, headers=headers, params=params, timeout=_TIMEOUT)
            resp.raise_for_status()
            data = resp.json()
            break
        except Exception as exc:
            if attempt == 2:
                raise
            logger.warning("lolesports schedule fetch attempt %d failed: %s", attempt, exc)

    events = ((data or {}).get("data") or {}).get("schedule", {}).get("events", []) or []
    rows: list[dict] = []
    for ev in events:
        if ev.get("type") != "match":
            continue
        match = ev.get("match") or {}
        match_id = str(match.get("id") or "").strip()
        if not match_id:
            continue
        teams = match.get("teams") or []
        if len(teams) != 2:
            continue
        team_a = to_oe_name((teams[0].get("name") or "").strip())
        team_b = to_oe_name((teams[1].get("name") or "").strip())
        if not team_a or not team_b or team_a == team_b:
            continue
        strategy = match.get("strategy") or {}
        try:
            best_of = int(strategy.get("count") or _DEFAULT_BO)
        except (TypeError, ValueError):
            best_of = _DEFAULT_BO
        rows.append({
            "match_id":   match_id,
            "start_time": ev.get("startTime", ""),
            "state":      ev.get("state", "unstarted"),
            "team_a":     team_a,
            "team_b":     team_b,
            "best_of":    best_of,
        })
    return rows


def refresh_schedule() -> int:
    """Fetch schedule and upsert into pro_schedule. Returns rows written; logs on failure."""
    try:
        rows = fetch_lck_schedule()
    except Exception as exc:
        logger.error("refresh_schedule: fetch failed: %s", exc)
        return 0
    now = datetime.now(timezone.utc).isoformat()
    for r in rows:
        db.upsert_pro_schedule(
            r["match_id"], LCK_LEAGUE_ID, r["start_time"], r["state"],
            r["team_a"], r["team_b"], r["best_of"], now,
        )
    logger.info("refresh_schedule: upserted %d LCK schedule rows", len(rows))
    return len(rows)


def _schedule_is_fresh() -> bool:
    last = db.get_pro_schedule_last_refresh()
    if not last:
        return False
    try:
        last_dt = datetime.fromisoformat(last.replace("Z", "+00:00"))
    except ValueError:
        return False
    if last_dt.tzinfo is None:
        last_dt = last_dt.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - last_dt) < timedelta(hours=_STALE_AFTER_HOURS)


def get_series_states_for_week(week_start_utc: str, week_end_utc: str) -> tuple[list[SeriesState], bool]:
    """Return (series_states, is_estimated) for the given week window.

    When the schedule is fresh, builds one SeriesState per scheduled non-completed
    series with its current (wins_a, wins_b) score derived from game_results.

    When the schedule is stale/empty, synthesises placeholder series for each pro
    team that's already played some games this week, so projections still render.
    `is_estimated=True` flags the fallback so the UI can caveat.
    """
    if not _schedule_is_fresh():
        return _synthesise_series_from_played(week_start_utc, week_end_utc), True

    # pro_schedule.start_time is ISO8601; expand date-only bounds so a match at
    # 20:00 on the final day of the week still falls inside the window.
    sched_lower = week_start_utc if "T" in week_start_utc else f"{week_start_utc}T00:00:00Z"
    sched_upper = week_end_utc   if "T" in week_end_utc   else f"{week_end_utc}T23:59:59Z"
    schedule_rows = db.get_pro_schedule_between(sched_lower, sched_upper)
    series_scores = db.get_series_scores_this_week(week_start_utc, week_end_utc)

    states: list[SeriesState] = []
    for row in schedule_rows:
        if row["state"] == "completed":
            continue
        team_a = row["team_a"]
        team_b = row["team_b"]
        best_of = row["best_of"] or _DEFAULT_BO
        score = series_scores.get(frozenset([team_a, team_b]), {})
        states.append(SeriesState(
            team_a=team_a,
            team_b=team_b,
            wins_a=int(score.get(team_a, 0)),
            wins_b=int(score.get(team_b, 0)),
            best_of=best_of,
        ))
    return states, False


def _synthesise_series_from_played(week_start_utc: str, week_end_utc: str) -> list[SeriesState]:
    """Fallback when the schedule table is stale/empty.

    For every pair of teams that has played at least one game this week,
    emit a placeholder SeriesState with their current score and best_of=3,
    so projections can still be computed off historical form.
    """
    series_scores = db.get_series_scores_this_week(week_start_utc, week_end_utc)
    states: list[SeriesState] = []
    for pair, score in series_scores.items():
        teams = sorted(pair)  # deterministic team_a/team_b ordering
        if len(teams) != 2:
            continue
        a, b = teams
        states.append(SeriesState(
            team_a=a, team_b=b,
            wins_a=int(score.get(a, 0)), wins_b=int(score.get(b, 0)),
            best_of=_DEFAULT_BO,
        ))
    return states


def _fetch_current_tournament_id(league_id: str = LCK_LEAGUE_ID) -> str | None:
    """Resolve the currently-active tournament ID for a league.

    Cached per-process for _TOURNAMENT_TTL_HOURS. Falls back to the most recent
    tournament if none overlap today (useful during off-season).
    """
    cached = _TOURNAMENT_CACHE.get(league_id)
    now = datetime.now(timezone.utc)
    if cached and (now - cached[1]) < timedelta(hours=_TOURNAMENT_TTL_HOURS):
        return cached[0]

    headers = {"x-api-key": _API_KEY}
    params = {"hl": "en-US", "leagueId": league_id}
    try:
        resp = requests.get(_TOURNAMENTS_URL, headers=headers, params=params, timeout=_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        logger.error("_fetch_current_tournament_id: request failed: %s", exc)
        return cached[0] if cached else None

    leagues = (((data or {}).get("data") or {}).get("leagues")) or []
    tournaments = leagues[0].get("tournaments") if leagues else []
    if not tournaments:
        return None

    today = now.date().isoformat()
    active = [t for t in tournaments if (t.get("startDate") or "") <= today <= (t.get("endDate") or "9999-12-31")]
    chosen = active[0] if active else max(tournaments, key=lambda t: t.get("startDate") or "")
    tid = str(chosen.get("id") or "").strip()
    if tid:
        _TOURNAMENT_CACHE[league_id] = (tid, now)
        logger.info("Resolved tournament %s (%s) for league %s", tid, chosen.get("slug"), league_id)
    return tid or None


def refresh_pro_standings(league_id: str = LCK_LEAGUE_ID) -> int:
    """Refresh pro_standings for a league. Returns rows written; logs on failure."""
    tid = _fetch_current_tournament_id(league_id)
    if not tid:
        logger.warning("refresh_pro_standings: no active tournament for league %s", league_id)
        return 0

    headers = {"x-api-key": _API_KEY}
    params = {"hl": "en-US", "tournamentId": tid}
    try:
        resp = requests.get(_STANDINGS_URL, headers=headers, params=params, timeout=_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        logger.error("refresh_pro_standings: request failed: %s", exc)
        return 0

    standings = (((data or {}).get("data") or {}).get("standings")) or []
    if not standings:
        return 0

    # Prefer the regular-season stage — later stages (e.g. "Road to MSI") may have
    # empty rankings while the split is in progress.
    stages = standings[0].get("stages") or []
    stage = next(
        (s for s in stages if (s.get("slug") or "").lower() == "regular_season"),
        stages[0] if stages else None,
    )
    if not stage:
        return 0
    stage_name = stage.get("name") or ""
    sections = stage.get("sections") or []
    if not sections:
        return 0
    rankings = sections[0].get("rankings") or []

    known_targets = _oe_names_from_aliases()
    now_iso = datetime.now(timezone.utc).isoformat()
    written = 0
    for entry in rankings:
        rank = entry.get("ordinal")
        for team in entry.get("teams") or []:
            raw_name = (team.get("name") or "").strip()
            if not raw_name:
                continue
            oe_name = to_oe_name(raw_name)
            if oe_name == raw_name and raw_name not in known_targets:
                logger.warning("refresh_pro_standings: team %r has no alias mapping — stored as-is", raw_name)
            record = team.get("record") or {}
            db.upsert_pro_standing(
                team_name=oe_name,
                league_id=league_id,
                tournament_id=tid,
                stage_name=stage_name,
                wins=int(record.get("wins") or 0),
                losses=int(record.get("losses") or 0),
                rank=rank,
                last_refreshed=now_iso,
            )
            written += 1
    logger.info("refresh_pro_standings: wrote %d standings rows (tournament=%s)", written, tid)
    return written


def _oe_names_from_aliases() -> set[str]:
    """Set of target OE team names known to team_aliases — used to spot unmapped API names."""
    from integrations.team_aliases import TEAM_ALIASES
    return set(TEAM_ALIASES.values())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    import json
    events = fetch_lck_schedule()
    print(f"Fetched {len(events)} events")
    print(json.dumps(events[:5], indent=2))
    print(f"Current LCK tournament: {_fetch_current_tournament_id()}")
    print(f"Standings rows written: {refresh_pro_standings()}")
