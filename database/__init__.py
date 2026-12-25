"""The OLD door to the 2026 database, kept only for the old service modules that are not replaced yet.

New code writes `from database import connection as db` instead (see connection.py). tests/test_guard.py
lists the files that may still use this door. When the last of them is gone, so can this file and every
module named below.

All callers use `import database as db; db.function_name(...)`. The public
surface is re-exported here from the domain submodules below. When adding a
new function, place it in the submodule that owns its domain rather than
here — this file is intentionally a pure index.

Layout:
  _connection.py   connection factory + schema/migrations (get_db, init_db)
  _common.py       shared SQL fragments (_SLOT_ORDER_CASE)
  teams.py         fantasy teams
  players.py       player records and aggregate stats
  rosters.py       draft picks, roster slots, draft queue, autopick
  waivers.py       waivers and waiver claims/priority
  legacy_trades.py trade offers, votes, status
  matchups.py      regular-season + playoff matchups, week scores, power rankings
  scores.py        game_results, fantasy_scores, standings, weekly stats, player form
  pro_schedule.py  LoL Esports schedule + standings, LCK game log
  settings.py      league settings, team logos, notifications, queued moves
  analysis.py      derived views (roster acquisition types, transaction history)
"""

from ._connection import get_db, get_db_path, init_db, _PROJECT_ROOT
from ._common import _SLOT_ORDER_CASE
from .teams import *
from .players import *
from .rosters import *
from .waivers import *
from .legacy_trades import *
from .matchups import *
from .scores import *
from .pro_schedule import *
from .settings import *
from .analysis import *
