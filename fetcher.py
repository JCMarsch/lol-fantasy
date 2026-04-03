"""
fetcher.py — Downloads 2026 Oracle's Elixir LCK match data and ingests it.

Oracle's Elixir CSV column reference (relevant columns):
  gameid, date, league, position, playername, teamname,
  result, kills, deaths, assists, total cs,
  firstbloodkill, barons, dragons

Opponent is derived (not a CSV column): the other team row sharing the same gameid.

Position values in OE:  top / jng / mid / bot / sup / team

Row types:
  - Player rows (position != 'team'): one row per player per game
  - Team rows   (position == 'team'): one row per team per game,
    holds team-level stats (barons, dragons, result)

Insertion convention used by scoring.py:
  - Player rows → player_name = IGN,       barons=0, dragons=0
  - Team rows   → player_name = team_name, kills/deaths/assists/cs=0,
                  barons/dragons from OE data
  player_name == team_name marks a team row in build_lookup_dicts().
"""

import logging
from datetime import date, datetime

import pandas as pd

import database as db
from scoring import calculate_scores

logger = logging.getLogger(__name__)

CSV_URL = "https://drive.google.com/uc?export=download&id=1hnpbrUpBMS1TZI7IovfpKeZfWJH1Aptm"

# OE uses abbreviated position names; map to our roles
POSITION_TO_ROLE = {
    "top": "Top",
    "jng": "Jungle",
    "mid": "Mid",
    "bot": "ADC",
    "sup": "Support",
}


# ── Download ──────────────────────────────────────────────────────────────────

def download_csv(url: str = None) -> pd.DataFrame:
    """Download the OE CSV and return it as a DataFrame."""
    if url is None:
        url = db.get_league_settings().get("csv_url", CSV_URL)
    logger.info("Downloading OE data from %s", url)
    df = pd.read_csv(url, low_memory=False)
    logger.info("Downloaded %d rows, columns: %s", len(df), list(df.columns[:10]))
    # Validate that this looks like OE data
    required = {"gameid", "date", "position"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(
            f"Downloaded file does not look like an OE CSV. "
            f"Missing columns: {missing}. "
            f"Got columns: {list(df.columns)}"
        )
    return df


# ── Helpers ───────────────────────────────────────────────────────────────────

def _existing_game_ids() -> set:
    """Return the set of game_ids already in game_results."""
    conn = db.get_db()
    rows = conn.execute("SELECT game_id FROM game_results WHERE game_id IS NOT NULL").fetchall()
    conn.close()
    return {r["game_id"] for r in rows}


def _safe_int(val, default=0) -> int:
    try:
        v = int(val)
        return v if v >= 0 else default
    except (TypeError, ValueError):
        return default


def _parse_date(val) -> str:
    """Normalise OE date values (timestamps or date strings) to YYYY-MM-DD."""
    if pd.isna(val):
        return str(date.today())
    s = str(val).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    # Last resort: take the first 10 characters
    return s[:10]


def _cs_column(df: pd.DataFrame) -> str:
    """Find whichever CS column OE is using in this file."""
    for candidate in ("total cs", "totcs", "minionkills"):
        if candidate in df.columns:
            return candidate
    raise KeyError(
        "Could not find a CS column in the CSV. "
        f"Available columns: {list(df.columns)}"
    )


# ── Ingestion ─────────────────────────────────────────────────────────────────

def ingest_dataframe(df: pd.DataFrame) -> tuple[int, int, set[str]]:
    """
    Filter, deduplicate, and insert LCK rows.

    Returns (player_rows_inserted, team_rows_inserted, new_dates).
    """
    # ── Filter to LCK only ────────────────────────────────────────────────────
    league_col = next((c for c in ("league", "tournament", "split") if c in df.columns), None)
    if league_col is None:
        raise ValueError(
            f"Cannot find a league/tournament column. Available: {list(df.columns)}"
        )
    df = df[df[league_col].str.upper() == "LCK"].copy()
    if df.empty:
        logger.warning("No LCK rows found in the CSV (league_col=%s).", league_col)
        return 0, 0, set()

    logger.info("LCK rows in CSV: %d", len(df))

    # ── Deduplicate against DB ────────────────────────────────────────────────
    existing = _existing_game_ids()

    cs_col = _cs_column(df)

    player_inserted = 0
    team_inserted = 0
    new_dates: set[str] = set()

    # ── Separate player and team rows ─────────────────────────────────────────
    player_df = df[df["position"].str.lower() != "team"].copy()
    team_df   = df[df["position"].str.lower() == "team"].copy()

    # ── Pre-build gameid → {team1, team2} from team rows ─────────────────────
    # OE has no opp_team column; derive opponent from the other team row sharing
    # the same gameid.
    gameid_to_teams: dict = {}
    for _, row in team_df.iterrows():
        gid   = str(row.get("gameid", "")).strip()
        tname = str(row.get("teamname", "")).strip()
        if gid and tname and tname.lower() != "nan":
            gameid_to_teams.setdefault(gid, set()).add(tname)

    def _get_opponent(base_gid: str, own_team: str) -> str:
        others = gameid_to_teams.get(base_gid, set()) - {own_team}
        return next(iter(others), "")

    # ── Build series tracker (shared by both loops) ───────────────────────────
    # Maps (date, frozenset({team, opponent})) → sorted list of base gameids.
    # OE gameids are sequential strings within a series, so sorting gives order.
    series_tracker: dict = {}

    def _series_game_num(game_date: str, team: str, opp: str, base_gid: str) -> int:
        """Return the 1-based game number within this series (date + two teams)."""
        if not opp:
            return 1
        key = (game_date, frozenset({team, opp}))
        bucket = series_tracker.setdefault(key, [])
        if base_gid not in bucket:
            bucket.append(base_gid)
            bucket.sort()
        return bucket.index(base_gid) + 1

    # ── Player rows ───────────────────────────────────────────────────────────
    for _, row in player_df.iterrows():
        game_id = str(row.get("gameid", "")).strip()
        if not game_id:
            continue

        # Build a per-player unique game_id  e.g. "LCKW1G1_Faker"
        player_name = str(row.get("playername", "")).strip()
        if not player_name or player_name.lower() in ("", "nan"):
            continue

        unique_id = f"{game_id}_{player_name}"
        game_date = _parse_date(row.get("date"))
        team_name = str(row.get("teamname", "")).strip()
        position  = str(row.get("position", "")).strip().lower()
        role      = POSITION_TO_ROLE.get(position)
        opp_name  = _get_opponent(game_id, team_name)
        champion  = str(row.get("champion", "")).strip()
        if champion.lower() == "nan":
            champion = ""

        # Auto-populate the players table from OE data
        if role and team_name and team_name.lower() != "nan":
            db.upsert_player(player_name, team_name, role)

        if unique_id in existing:
            continue

        # first_blood: OE has 'firstbloodkill' (player who scored FB) or
        # 'firstblood' (team that earned FB).  We want the individual kill.
        first_blood = _safe_int(
            row.get("firstbloodkill", row.get("firstblood", 0))
        )

        game_num = _series_game_num(game_date, team_name, opp_name, game_id)

        inserted = db.insert_game_result(
            date=game_date,
            player_name=player_name,
            team_name=team_name,
            kills=_safe_int(row.get("kills")),
            deaths=_safe_int(row.get("deaths")),
            assists=_safe_int(row.get("assists")),
            cs=_safe_int(row.get(cs_col)),
            win=_safe_int(row.get("result")),
            first_blood=first_blood,
            barons=0,    # team-level stat; stored on team row only
            dragons=0,   # team-level stat; stored on team row only
            game_id=unique_id,
            opponent_name=opp_name,
            series_game_number=game_num,
            champion=champion,
            base_game_id=game_id,
        )
        if inserted:
            player_inserted += 1
            new_dates.add(game_date)

    # ── Team rows ─────────────────────────────────────────────────────────────
    # One row per team per game. player_name is set to team_name so that
    # build_lookup_dicts() can identify it as a team row.
    for _, row in team_df.iterrows():
        game_id = str(row.get("gameid", "")).strip()
        if not game_id:
            continue

        team_name = str(row.get("teamname", "")).strip()
        if not team_name or team_name.lower() in ("", "nan"):
            continue

        unique_id = f"{game_id}_TEAM_{team_name}"
        if unique_id in existing:
            continue

        game_date = _parse_date(row.get("date"))
        opp_name  = _get_opponent(game_id, team_name)

        game_num = _series_game_num(game_date, team_name, opp_name, game_id)

        inserted = db.insert_game_result(
            date=game_date,
            player_name=team_name,   # convention: player_name == team_name → team row
            team_name=team_name,
            kills=0,
            deaths=0,
            assists=0,
            cs=0,
            win=_safe_int(row.get("result")),
            first_blood=0,
            barons=_safe_int(row.get("barons")),
            dragons=_safe_int(row.get("dragons")),
            game_id=unique_id,
            opponent_name=opp_name,
            series_game_number=game_num,
            base_game_id=game_id,
        )
        if inserted:
            team_inserted += 1
            new_dates.add(game_date)

    logger.info(
        "Inserted %d player rows, %d team rows across %d date(s).",
        player_inserted, team_inserted, len(new_dates),
    )
    return player_inserted, team_inserted, new_dates


# ── Score recalculation ───────────────────────────────────────────────────────

def recalculate_new_dates(new_dates: set[str]):
    """Call calculate_scores() for every date that received new data."""
    for d in sorted(new_dates):
        count = calculate_scores(d)
        logger.info("Scored %d entries for %s.", count, d)


# ── Entry point ───────────────────────────────────────────────────────────────

def run_daily_fetch(target_date: date = None) -> int:
    """
    Download the full OE CSV, ingest any new LCK rows, and recalculate
    fantasy scores for affected dates.

    target_date is accepted for scheduler compatibility but OE publishes
    a rolling file so we always process the whole CSV (new rows only).

    Returns total number of newly inserted rows.
    """
    df = download_csv()
    player_rows, team_rows, new_dates = ingest_dataframe(df)
    if new_dates:
        recalculate_new_dates(new_dates)
    return player_rows + team_rows


# ── Manual single-result entry ────────────────────────────────────────────────

def ingest_result(game_date, player_name, team_name, kills, deaths, assists,
                  cs, win, first_blood=False, barons=0, dragons=0,
                  game_id=None) -> bool:
    """
    Insert a single player game result manually (e.g. from the admin panel
    or for data corrections).

    Returns True if the row was new, False if a duplicate game_id was skipped.
    game_id should uniquely identify this player+game combination.
    If omitted, a synthetic key is generated (no dedup guarantee).
    """
    if game_id is None:
        game_id = f"{game_date}-{team_name}-{player_name}-manual"

    inserted = db.insert_game_result(
        date=str(game_date),
        player_name=player_name,
        team_name=team_name,
        kills=int(kills),
        deaths=int(deaths),
        assists=int(assists),
        cs=int(cs),
        win=int(bool(win)),
        first_blood=int(bool(first_blood)),
        barons=int(barons),
        dragons=int(dragons),
        game_id=game_id,
    )
    if inserted:
        logger.info("Inserted manual result: %s %s (%s)", game_date, player_name, game_id)
        from scoring import calculate_scores
        from datetime import date as _date
        calculate_scores(str(game_date))
    else:
        logger.debug("Duplicate skipped: %s", game_id)
    return inserted


# ── Image fetch via Riot Esports API ─────────────────────────────────────────
# Uses the read-only public key embedded in the lolesports.com frontend.
# Endpoint: https://esports-api.lolesports.com/persisted/gw/getTeams

_RIOT_API_KEY  = "0TvQnueqKa5mxJntVWt0w4LpLfEkrV1Ta8rQBb9Z"
_RIOT_TEAMS_URL = "https://esports-api.lolesports.com/persisted/gw/getTeams?hl=en-US"

# Leagues whose teams we want images for
_TARGET_LEAGUES = {"lck", "lcs", "lec", "lpl", "pcs", "vcs", "cblol", "ljl"}

# Riot API full names → Oracle's Elixir short names (stored under both keys)
_TEAM_ALIASES = {
    # LCK
    "Gen.G":               "Gen G",
    "Gen G":               "Gen.G",
    "Gen":                 "Gen.G",
    "Gen.G Esports":       "Gen.G",
    "Hanwha Life Esports": "HLE",
    "KT Rolster":          "KT",
    "Dplus KIA":           "DK",
    "BNK FearX":           "BNK Fearless",
    "Nongshim RedForce":   "NS",
    "Kwangdong Freecs":    "KDF",
    # LCS
    "Cloud9":              "C9",
    "Team Liquid":         "TL",
    "100 Thieves":         "100T",
    "FlyQuest":            "FLY",
    # LEC
    "G2 Esports":          "G2",
    "Fnatic":              "FNC",
    "Team Vitality":       "VIT",
    "SK Gaming":           "SK",
    "Team BDS":            "BDS",
    "Karmine Corp":        "KC",
    # LPL
    "JDG Intel Esports Club": "JDG",
    "Bilibili Gaming":     "BLG",
    "EDward Gaming":       "EDG",
    "Top Esports":         "TES",
    "Weibo Gaming":        "WBG",
    "NingBoStar TT":       "TT",
    "LNG Esports":         "LNG",
    "Royal Never Give Up": "RNG",
    "Oh My God":           "OMG",
    "FunPlus Phoenix":     "FPX",
    "Invictus Gaming":     "IG",
}


def _norm(name: str) -> str:
    """Normalise a team name for fuzzy comparison: lowercase, strip spaces/dots/dashes."""
    return name.lower().replace(" ", "").replace(".", "").replace("-", "").replace("_", "")


def fetch_images() -> dict:
    """
    Fetches player headshots and team logos from the Riot Esports API and
    updates the database.

    Returns a summary dict: {players_updated, teams_updated, errors}
    """
    import requests

    headers = {"x-api-key": _RIOT_API_KEY}
    summary = {"players_updated": 0, "teams_updated": 0, "errors": []}
    api_logos: dict = {}  # normalised_name → (original_name, logo_url)

    try:
        resp = requests.get(_RIOT_TEAMS_URL, headers=headers, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:
        summary["errors"].append(f"API request failed: {exc}")
        logger.error("fetch_images: API request failed: %s", exc)
        return summary

    teams = data.get("data", {}).get("teams", [])
    if not teams:
        summary["errors"].append("No teams returned from API")
        return summary

    # Build a lookup of existing player names (lowercase) → DB player_name
    conn = db.get_db()
    db_players = conn.execute("SELECT player_name FROM players").fetchall()
    conn.close()
    name_map = {r["player_name"].lower(): r["player_name"] for r in db_players}

    for team in teams:
        league_slug = (team.get("homeLeague") or {}).get("name", "").lower()
        if league_slug and league_slug not in _TARGET_LEAGUES:
            continue  # skip non-target leagues

        team_name = team.get("name", "").strip()
        logo_url  = team.get("image", "")

        if team_name and logo_url:
            db.upsert_team_logo(team_name, logo_url)
            summary["teams_updated"] += 1
            # Also store under the Oracle's Elixir short name if one exists
            alias = _TEAM_ALIASES.get(team_name)
            if alias:
                db.upsert_team_logo(alias, logo_url)
            # Build lookup for fuzzy pass below
            api_logos[_norm(team_name)] = (team_name, logo_url)
            if alias:
                api_logos[_norm(alias)] = (alias, logo_url)

        for player in team.get("players", []):
            summoner  = (player.get("summonerName") or "").strip()
            image_url = player.get("image", "")
            if not summoner or not image_url:
                continue

            # Match against DB player names (case-insensitive)
            db_name = name_map.get(summoner.lower())
            if db_name:
                conn2 = db.get_db()
                try:
                    conn2.execute(
                        "UPDATE players SET image_url = ? WHERE player_name = ?",
                        (image_url, db_name),
                    )
                    conn2.commit()
                finally:
                    conn2.close()
                summary["players_updated"] += 1

    # ── Fuzzy pass: match any player team_name not yet in team_logos ──────────
    # This handles spelling differences between Riot API and Oracle's Elixir
    # (e.g. "Gen.G" vs "Gen G", "Dplus KIA" vs "DK") without a manual alias list.
    if api_logos:
        conn3 = db.get_db()
        try:
            player_teams = conn3.execute(
                "SELECT DISTINCT team_name FROM players WHERE team_name IS NOT NULL AND team_name != ''"
            ).fetchall()
            existing = {r["team_name"] for r in conn3.execute("SELECT team_name FROM team_logos").fetchall()}
        finally:
            conn3.close()

        for row in player_teams:
            db_name = row["team_name"]
            if db_name in existing:
                continue
            key = _norm(db_name)
            match = api_logos.get(key)
            if match:
                _, logo_url = match
                db.upsert_team_logo(db_name, logo_url)
                existing.add(db_name)
                summary["teams_updated"] += 1
                logger.info("fetch_images: fuzzy-matched '%s' → logo stored", db_name)

    logger.info(
        "fetch_images: updated %d player images, %d team logos.",
        summary["players_updated"], summary["teams_updated"],
    )
    return summary


# ── Manual / CLI usage ────────────────────────────────────────────────────────

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )
    db.init_db()
    total = run_daily_fetch()
    print(f"Done. {total} new rows inserted.")
