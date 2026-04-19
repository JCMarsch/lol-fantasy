"""Fantasy points projection math.

Pure, deterministic functions: no Flask, no DB, no HTTP. Everything in here
takes plain values in and returns plain values out so it can be unit-tested
without fixtures.

The two things we project:
  1. How many games a pro team has left to play this week, accounting for
     the fact that a BO3 can end 2-0 (i.e. `best_of - games_played` is an
     upper bound, not an expectation).
  2. A player's expected points per game, blended from their own historical
     PPG-in-wins vs PPG-in-losses, weighted by their team's win probability.

Callers assemble the inputs (series schedule, standings, form) and hand them
to `project_matchup`, which returns a `MatchupProjection` the template can
render directly.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable, Mapping


@dataclass(frozen=True)
class SeriesState:
    """One scheduled (or in-progress) pro series."""
    team_a: str
    team_b: str
    wins_a: int
    wins_b: int
    best_of: int


@dataclass(frozen=True)
class TeamForm:
    """Per-player historical PPG, split by game outcome."""
    avg_ppg_wins: float
    avg_ppg_losses: float


@dataclass(frozen=True)
class MatchupProjection:
    home_total: float
    away_total: float
    per_player_points: Mapping[str, float] = field(default_factory=dict)
    per_player_ppg: Mapping[str, float] = field(default_factory=dict)
    per_team_expected_games: Mapping[str, float] = field(default_factory=dict)


# ── Primitives ────────────────────────────────────────────────────────────────

def expected_games_remaining(best_of: int, wins_a: int, wins_b: int, p: float) -> float:
    """Expected games left in a series given win-probability `p` for team A.

    BO3 is handled exactly via a state table. For any other `best_of`, falls
    back to the (crude) upper bound `best_of - games_played` — good enough
    until we add closed-form BO5 later.
    """
    needed = best_of // 2 + 1
    if wins_a >= needed or wins_b >= needed:
        return 0.0

    if best_of != 3:
        return max(0.0, float(best_of - wins_a - wins_b))

    # BO3 state table
    if wins_a == 0 and wins_b == 0:
        return 2.0 + 2.0 * p * (1.0 - p)
    if wins_a == 1 and wins_b == 0:
        return 1.0 + (1.0 - p)
    if wins_a == 0 and wins_b == 1:
        return 1.0 + p
    if wins_a == 1 and wins_b == 1:
        return 1.0
    return 0.0


def blended_ppg(p: float, ppg_wins: float, ppg_losses: float) -> float:
    """Expected points per game given win probability `p`."""
    return p * ppg_wins + (1.0 - p) * ppg_losses


def team_win_probability(
    wins_a: int, matches_a: int,
    wins_b: int, matches_b: int,
    min_matches: int = 3,
) -> float:
    """Bradley-Terry-style normalised win probability for team A vs B.

    Returns 0.5 when either team has fewer than `min_matches` — small-sample
    win rates are noisy, and early-split projections should start neutral
    and sharpen as data accrues.
    """
    if matches_a < min_matches or matches_b < min_matches:
        return 0.5
    wr_a = wins_a / matches_a if matches_a else 0.0
    wr_b = wins_b / matches_b if matches_b else 0.0
    denom = wr_a + wr_b
    if denom <= 0:
        return 0.5
    return wr_a / denom


# ── Orchestration ─────────────────────────────────────────────────────────────

def project_matchup(
    home_rows: Iterable[Mapping],
    away_rows: Iterable[Mapping],
    series_states: Iterable[SeriesState],
    team_form: Mapping[str, TeamForm],
    team_records: Mapping[str, tuple[int, int]],
) -> MatchupProjection:
    """Roll per-series expectations up to per-player and per-team projections.

    `home_rows` / `away_rows`: mapping-like objects with `player_name` and
        `pro_team` keys (roster rows from the matchup route).
    `series_states`: every scheduled or in-progress series this week.
    `team_form`: {player_name: TeamForm} — pre-computed in `calculate_form`.
    `team_records`: {pro_team: (wins, matches)} for win-probability priors,
        typically sourced from `pro_standings`.
    """
    home_list = list(home_rows)
    away_list = list(away_rows)

    # {pro_team: [(expected_games_for_this_series, p_for_this_team), ...]}
    contribs: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for s in series_states:
        wins_a, matches_a = team_records.get(s.team_a, (0, 0))
        wins_b, matches_b = team_records.get(s.team_b, (0, 0))
        p = team_win_probability(wins_a, matches_a, wins_b, matches_b)
        e = expected_games_remaining(s.best_of, s.wins_a, s.wins_b, p)
        if e <= 0:
            continue
        contribs[s.team_a].append((e, p))
        contribs[s.team_b].append((e, 1.0 - p))

    per_team_expected_games = {t: sum(e for e, _ in pairs) for t, pairs in contribs.items()}

    def _project_side(rows: list) -> tuple[float, dict[str, float]]:
        total = 0.0
        per_player: dict[str, float] = {}
        for row in rows:
            name = row["player_name"] if "player_name" in row.keys() else None
            pro_team = row["pro_team"] if "pro_team" in row.keys() else None
            if not name or not pro_team:
                continue
            form = team_form.get(name)
            if not form:
                continue
            pts = sum(
                e * blended_ppg(p, form.avg_ppg_wins, form.avg_ppg_losses)
                for e, p in contribs.get(pro_team, [])
            )
            if pts > 0:
                per_player[name] = pts
                total += pts
        return total, per_player

    home_total, home_per_player = _project_side(home_list)
    away_total, away_per_player = _project_side(away_list)

    per_player_points = {**home_per_player, **away_per_player}
    per_player_ppg = _weighted_ppg_for_rows(home_list + away_list, team_form, contribs)

    return MatchupProjection(
        home_total=round(home_total, 1),
        away_total=round(away_total, 1),
        per_player_points=per_player_points,
        per_player_ppg=per_player_ppg,
        per_team_expected_games=per_team_expected_games,
    )


def _weighted_ppg_for_rows(
    rows: list,
    team_form: Mapping[str, TeamForm],
    contribs: Mapping[str, list[tuple[float, float]]],
) -> dict[str, float]:
    """Expected PPG per player, weighted by each remaining series' expected games.

    When the player's team has no upcoming series, fall back to the midpoint
    of win/loss PPG so the Est-PPG UI column still has a sensible value.
    """
    result: dict[str, float] = {}
    for row in rows:
        name = row["player_name"] if "player_name" in row.keys() else None
        pro_team = row["pro_team"] if "pro_team" in row.keys() else None
        if not name:
            continue
        form = team_form.get(name)
        if not form:
            continue
        pairs = contribs.get(pro_team, []) if pro_team else []
        total_e = sum(e for e, _ in pairs)
        if total_e > 0:
            result[name] = sum(
                e * blended_ppg(p, form.avg_ppg_wins, form.avg_ppg_losses)
                for e, p in pairs
            ) / total_e
        else:
            result[name] = 0.5 * (form.avg_ppg_wins + form.avg_ppg_losses)
    return result
