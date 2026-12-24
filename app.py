"""Flask app factory for the LoL fantasy league.

All routes live in blueprints/*.py. This file is intentionally thin: it wires
the app together, registers blueprints, runs schema migrations via db.init_db,
applies saved scoring weights, starts the scheduler, and exposes the
context_processor that templates rely on.
"""

from dotenv import load_dotenv
load_dotenv()

import os

from flask import Flask

import database as db
from services import draft as draft_manager
from services import legacy_scoring as scoring_module
from auth import get_current_user
from scheduler import start_scheduler

from blueprints.account import account_bp
from blueprints.admin import admin_bp
from blueprints.auth import auth_bp
from blueprints.draft import draft_bp
from blueprints.lck import lck_bp
from blueprints.trades import trades_bp
from blueprints.views import views_bp
from blueprints.waivers import waivers_bp


app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-me-before-sharing")

for bp in (auth_bp, account_bp, admin_bp, draft_bp, lck_bp,
           trades_bp, views_bp, waivers_bp):
    app.register_blueprint(bp)

db.init_db()
scoring_module.apply_weights(db.get_league_settings())
start_scheduler(app)


# ── Data Dragon champion icon version ────────────────────────────────────────
_DDRAGON_FALLBACK = "26.6.1"
_DDRAGON_VERSION: str | None = None


def _get_ddragon_version() -> str:
    """Return the current Data Dragon patch version, cached per process.

    Fetched lazily on first call so a fresh gunicorn worker isn't blocked on
    network during import; falls back to a known recent version on failure.
    """
    global _DDRAGON_VERSION
    if _DDRAGON_VERSION is not None:
        return _DDRAGON_VERSION
    try:
        import requests
        r = requests.get(
            "https://ddragon.leagueoflegends.com/api/versions.json", timeout=5
        )
        if r.ok:
            _DDRAGON_VERSION = r.json()[0]
            return _DDRAGON_VERSION
    except Exception:
        pass
    _DDRAGON_VERSION = _DDRAGON_FALLBACK
    return _DDRAGON_VERSION


@app.context_processor
def inject_globals():
    """Context processor: values every template expects in its locals."""
    user  = get_current_user()
    count = 0
    if user and user["fantasy_team_id"]:
        count = db.get_unread_count(user["fantasy_team_id"])
    state = draft_manager.load_state()
    draft_complete = bool(state and state.get("complete"))
    return {
        "unread_notifications": count,
        "draft_complete": draft_complete,
        "team_logos": db.get_all_team_logos(),
        "ddragon_version": _get_ddragon_version(),
        "league_settings": db.get_league_settings(),
    }


if __name__ == "__main__":
    app.run(debug=True)
