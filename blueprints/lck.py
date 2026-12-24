"""LCK (LoL Esports pro league) views."""

from itertools import groupby

from flask import (
    Blueprint, render_template, redirect, url_for, flash,
)

import database as db
from integrations import lolesports_schedule as lolesports_mod
from auth import login_required
from services.legacy_scoring import calc_player_points


lck_bp = Blueprint("lck", __name__)


@lck_bp.route("/lck")
@login_required
def lck_results():
    games = db.get_lck_games()
    grouped = [(date_key, list(date_games))
               for date_key, date_games in groupby(games, key=lambda r: r["date"])]
    return render_template("lck_results.html", grouped=grouped)


@lck_bp.route("/lck/schedule")
@login_required
def lck_schedule():
    upcoming = db.get_upcoming_pro_schedule(lolesports_mod.LCK_LEAGUE_ID, limit=30)
    recent   = db.get_recent_pro_schedule(lolesports_mod.LCK_LEAGUE_ID, limit=10)

    def _day(row):
        return (row["start_time"] or "")[:10]
    upcoming_grouped = [(day, list(items)) for day, items in groupby(upcoming, key=_day)]

    last_refreshed = db.get_pro_schedule_last_refresh()
    return render_template(
        "lck_schedule.html",
        upcoming_grouped=upcoming_grouped,
        recent=recent,
        last_refreshed=(last_refreshed[:16].replace("T", " ") if last_refreshed else None),
    )


@lck_bp.route("/lck/standings")
@login_required
def lck_standings():
    standings = db.get_pro_standings(lolesports_mod.LCK_LEAGUE_ID)
    stage_name = standings[0]["stage_name"] if standings else None
    last_refreshed = standings[0]["last_refreshed"] if standings else None
    return render_template(
        "lck_standings.html",
        standings=standings,
        stage_name=stage_name,
        last_refreshed=(last_refreshed[:16].replace("T", " ") if last_refreshed else None),
    )


@lck_bp.route("/lck/game/<path:base_game_id>")
@login_required
def lck_game_detail(base_game_id):
    ROLE_ORDER = ["Top", "Jungle", "Mid", "ADC", "Support"]
    rows = db.get_lck_game_detail(base_game_id)
    if not rows:
        flash("Game not found.")
        return redirect(url_for("lck.lck_results"))

    teams = sorted({r["team_name"] for r in rows})
    team_a = teams[0] if len(teams) > 0 else ""
    team_b = teams[1] if len(teams) > 1 else ""

    team_a_map = {}
    team_b_map = {}
    for r in rows:
        role = r["role"] or "Unknown"
        pts  = calc_player_points(r["kills"], r["deaths"], r["assists"], r["cs"], r["win"])
        entry = dict(r) | {"pts": pts}
        if r["team_name"] == team_a:
            team_a_map[role] = entry
        else:
            team_b_map[role] = entry

    lanes = [
        {"role": role, "a": team_a_map.get(role), "b": team_b_map.get(role)}
        for role in ROLE_ORDER
    ]
    team_a_win = bool(team_a_map) and any(
        entry.get("win") for entry in team_a_map.values()
    )
    game_date = rows[0]["date"] if rows else ""
    game_num  = rows[0]["series_game_number"] if rows else 1
    return render_template(
        "lck_game_detail.html",
        game_date=game_date, game_num=game_num,
        team_a=team_a, team_b=team_b,
        team_a_win=team_a_win,
        lanes=lanes,
        base_game_id=base_game_id,
    )
