# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What This Is

A Flask-based fantasy league app for LCK (League of Legends). Users draft pro players, manage rosters via waivers/trades, and compete in weekly head-to-head matchups scored from real game data (Oracle's Elixir CSV).

## Running Locally

```bash
pip install -r requirements.txt
cp .env.example .env        # set SECRET_KEY
python fetcher.py            # download Oracle's Elixir data
python app.py                # http://localhost:5000
```

## Testing

`pytest` covers scoring, projections, matchups, trades, helpers, fetcher, queued moves, drafts, and Flask route smoke tests (under `tests/`). Run the full suite with:

```bash
python3 -m pytest tests/
```

**Run tests before every commit and before pushing.** This is non-negotiable: the prod 500 from `sqlite3.Row.get()` would have been caught by the route smoke tests. If a change touches a Flask route, add a smoke test in `tests/test_routes.py` that exercises the route end-to-end with the `app_client` fixture.

No linter configured.

### sqlite3.Row gotcha

`sqlite3.Row` does **not** implement `.get(key, default)` on any CPython version (including 3.12). It supports `row[key]`, `row[i]`, `row.keys()`, `len(row)`, and `dict(row)` — nothing else. Calling `.get()` on a Row is an `AttributeError` at runtime, so always either:

- use bracket access (`row["col"]`) when the column is guaranteed by the schema, or
- convert first: `rd = dict(row); rd.get("col", default)`.

## Architecture

**Stack:** Flask 3.0+ / SQLite (WAL mode) / APScheduler / Jinja2 templates / Gunicorn

**No ORM.** All database access is raw sqlite3 in `database.py`. Queries return `sqlite3.Row` objects (dict-like access). Foreign keys and WAL mode enabled at connection time.

### Core Modules

| File | Role |
|------|------|
| `app.py` | All Flask routes (~40 routes), context processors, entry point |
| `database.py` | All SQL queries and table definitions (`init_db()` creates/migrates tables) |
| `fetcher.py` | Downloads Oracle's Elixir CSV, filters to LCK, ingests into `game_results` |
| `scoring.py` | Calculates fantasy points per player/team per game date |
| `waivers.py` | Drop/claim/pickup with 24-hour waiver period and priority ordering |
| `trades.py` | Offer/accept/veto flow with 24-hour veto window |
| `matchups.py` | Double round-robin scheduling (10 weeks), weekly score accumulation |
| `draft.py` | Snake draft state machine, persisted to `draft_state.json` |
| `queued_moves.py` | Queues roster moves during lock window (Tue 22:00–Sun 22:00 UTC) |
| `scheduler.py` | APScheduler jobs: daily fetch, midnight waivers, weekly finalization |
| `auth.py` | `@login_required` and `@admin_required` decorators, session helpers |
| `notifications.py` | In-app notifications + optional Gmail |

### Key Patterns

- **Routes in `app.py`** are grouped by feature: auth, standings, draft, waivers, trades, matchups, admin. All protected routes use `@login_required` or `@admin_required`.
- **Database migrations** are inline `ALTER TABLE` in `init_db()` — check `PRAGMA table_info` then add columns if missing.
- **Scoring is customizable** via `league_settings` table (admin panel at `/admin/league-settings`). Default: kills×3, deaths×-1, assists×1.5, CS/10×0.5, win×2 for players; wins×5, baron×1, dragon×1, clean sweep×3, perfect game×5 for team slot.
- **Lock window** (Tue 22:00–Sun 22:00 UTC): roster moves are queued in `queued_moves` table, executed Sun 22:00 UTC at roster unlock — queued waiver claims land in `waiver_claims` before the next midnight waiver pass.
- **Waiver priority**: worst-standing team gets first claim. After a successful claim, team drops to bottom of priority list.
- **Oracle's Elixir ingestion**: CSV has no opponent column — `fetcher.py` derives opponents by building a `gameid → {team1, team2}` map from team rows.
- **Champion icons**: `_champ_key()` in `app.py` maps champion names to Riot Data Dragon filenames, handling aliases (e.g., "Wukong" → "MonkeyKing").

### Scheduled Jobs (APScheduler, in-process)

| Job | Schedule | Action |
|-----|----------|--------|
| Daily fetch | 14:00, 20:00, 23:00 UTC | Ingest OE CSV, recalculate scores, process trades |
| Waiver processing | 00:00 UTC | Process pending claims by priority |
| Week finalization | Sun 23:59 UTC | Lock matchup scores, determine winners |
| Queued moves | Sun 22:00 UTC | Execute lock-window roster moves at roster unlock |
| Power rankings | Wed 00:30 UTC | Calculate rankings |

## Deployment

- **Fly.io** (`fly.toml`): LHR region, persistent volume at `/data` for SQLite DB and draft state
- **PythonAnywhere**: Set `DISABLE_SCHEDULER=1` and use their scheduled task for daily fetch instead

## Environment Variables

- `SECRET_KEY` (required) — Flask session signing
- `DATABASE_PATH` — SQLite file location (default: `./lol_fantasy.db`)
- `DATA_DIR` — Directory for `draft_state.json` (default: project root)
- `GMAIL_USER` / `GMAIL_PASSWORD` — Optional email notifications
- `DISABLE_SCHEDULER` — Set to `1` to skip APScheduler (PythonAnywhere)
