"""
Detect LCK splits from the pattern of game dates in `game_results`.

LCK takes a multi-week break between splits (playoffs → off-season → next
split). We identify split boundaries by scanning the distinct game dates in
order and splitting on any gap larger than GAP_THRESHOLD_DAYS.

Keeping this logic off the DB layer means no schema migrations and the
detection stays self-healing as new games are ingested.
"""

from datetime import date, timedelta
from database import get_db

GAP_THRESHOLD_DAYS = 14


def _season_word(start: date) -> str:
    m = start.month
    if m <= 5:
        return "Spring"
    if m <= 9:
        return "Summer"
    return "Worlds"


def _fmt_range(start: date, end: date) -> str:
    if start.year == end.year:
        return f"{start.strftime('%b %d')} – {end.strftime('%b %d')}, {start.year}"
    return f"{start.strftime('%b %d, %Y')} – {end.strftime('%b %d, %Y')}"


def _slug(start: date) -> str:
    # e.g. "2026-04-01" -> "2026-04"; collisions are disambiguated in get_splits.
    return f"{start.year}-{start.month:02d}"


def get_splits() -> list[dict]:
    """
    Chronological splits (oldest first). Empty list if no games ingested.

    Each entry:
      {"key": "2026-spring", "name": "Spring 2026",
       "start_date": "2026-01-15", "end_date": "2026-04-19"}
    """
    conn = get_db()
    rows = conn.execute(
        "SELECT DISTINCT date FROM game_results ORDER BY date ASC"
    ).fetchall()
    conn.close()

    dates: list[date] = []
    for r in rows:
        try:
            dates.append(date.fromisoformat(r["date"]))
        except (ValueError, TypeError):
            continue

    if not dates:
        return []

    chunks: list[list[date]] = [[dates[0]]]
    for d in dates[1:]:
        if (d - chunks[-1][-1]) > timedelta(days=GAP_THRESHOLD_DAYS):
            chunks.append([d])
        else:
            chunks[-1].append(d)

    splits: list[dict] = []
    used_keys: set[str] = set()
    for chunk in chunks:
        start, end = chunk[0], chunk[-1]
        season = _season_word(start)
        name = f"{season} {start.year} · {_fmt_range(start, end)}"
        key = _slug(start)
        if key in used_keys:
            i = 2
            while f"{key}-{i}" in used_keys:
                i += 1
            key = f"{key}-{i}"
        used_keys.add(key)
        splits.append({
            "key": key,
            "name": name,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
        })
    return splits


def get_current_split() -> dict | None:
    splits = get_splits()
    return splits[-1] if splits else None


def get_split_by_key(key: str) -> dict | None:
    for s in get_splits():
        if s["key"] == key:
            return s
    return None


def resolve_split_filter(split_param: str | None) -> tuple[dict | None, str]:
    """
    Turn a ?split= query param into (split_dict_or_None, selected_key).

    Semantics:
      - "all"                 → (None, "all")          no filter
      - known split key       → (split, key)           that split
      - None / unknown / ""   → (current, "current")   default to current split
      - no splits at all      → (None, "all")          (degrade to no filter)
    """
    splits = get_splits()
    if not splits:
        return None, "all"
    if split_param == "all":
        return None, "all"
    if split_param:
        for s in splits:
            if s["key"] == split_param:
                return s, s["key"]
    return splits[-1], "current"
