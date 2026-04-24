"""
auth.py — Login/session decorators and helpers.

Session keys set on login:
  session["user_id"]         — int
  session["username"]        — str
  session["is_admin"]        — bool
  session["fantasy_team_id"] — int or None
"""

from functools import wraps
from flask import session, redirect, url_for, flash


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in to continue.")
            return redirect(url_for("auth.login"))
        return f(*args, **kwargs)
    return decorated


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in to continue.")
            return redirect(url_for("auth.login"))
        if not session.get("is_admin"):
            flash("Admin access required.")
            return redirect(url_for("views.standings"))
        return f(*args, **kwargs)
    return decorated


def get_current_user():
    """Return a dict of the logged-in user's session data, or None."""
    if "user_id" not in session:
        return None
    return {
        "id":               session["user_id"],
        "username":         session["username"],
        "is_admin":         session.get("is_admin", False),
        "fantasy_team_id":  session.get("fantasy_team_id"),
        "pred_weight_l3":      session.get("pred_weight_l3",     0.5),
        "pred_weight_avg":     session.get("pred_weight_avg",    0.3),
        "pred_weight_vs_opp":  session.get("pred_weight_vs_opp", 0.2),
    }


def is_team_owner(fantasy_team_id):
    """True if the current user owns this fantasy team, or is admin."""
    user = get_current_user()
    if not user:
        return False
    return user["is_admin"] or user["fantasy_team_id"] == fantasy_team_id
