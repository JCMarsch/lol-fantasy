"""Trade routes: offer / respond / veto flows."""

from flask import (
    Blueprint, render_template, request, redirect, url_for, flash,
)

import database as db
from services import legacy_trades as trade_engine
from auth import login_required, get_current_user


trades_bp = Blueprint("trades", __name__)


@trades_bp.route("/trades")
@login_required
def trades_page():
    all_trades = db.get_all_trades()
    trade_list = [
        {"trade": t, "players": db.get_trade_players(t["id"])}
        for t in all_trades
    ]
    tx_history = db.get_transaction_history(limit=40)
    return render_template("trades.html", trade_list=trade_list, tx_history=tx_history)


@trades_bp.route("/trades/offer", methods=["GET", "POST"])
@login_required
def trade_offer():
    user = get_current_user()
    if not user or not user["fantasy_team_id"]:
        flash("You need a fantasy team to offer trades.")
        return redirect(url_for("trades.trades_page"))

    my_team_id = user["fantasy_team_id"]
    all_teams  = [t for t in db.get_all_fantasy_teams() if t["id"] != my_team_id]

    if request.method == "GET":
        target_team_id  = request.args.get("team_id")
        target_roster   = []
        target_team_pick = None
        if target_team_id:
            target_roster    = db.get_players_on_roster(int(target_team_id))
            target_team_pick = db.get_roster_team_slot(int(target_team_id))
        my_roster    = db.get_players_on_roster(my_team_id)
        my_team_pick = db.get_roster_team_slot(my_team_id)
        return render_template("trade_offer.html", all_teams=all_teams,
                               my_roster=my_roster, target_roster=target_roster,
                               my_team_pick=my_team_pick, target_team_pick=target_team_pick,
                               selected_team_id=int(target_team_id) if target_team_id else None)

    receiving_id         = int(request.form.get("receiving_team_id", 0))
    offered_ids          = [int(x) for x in request.form.getlist("offered_ids")]
    requested_ids        = [int(x) for x in request.form.getlist("requested_ids")]
    offered_team_pick    = request.form.get("offered_team_pick", "").strip() or None
    requested_team_pick  = request.form.get("requested_team_pick", "").strip() or None

    ok, err = trade_engine.offer_trade(
        my_team_id, receiving_id, offered_ids, requested_ids,
        offered_team_pick=offered_team_pick,
        requested_team_pick=requested_team_pick,
    )
    if ok:
        flash("Trade offer sent!")
        return redirect(url_for("trades.trades_page"))
    flash(err)
    return redirect(url_for("trades.trade_offer"))


@trades_bp.route("/trades/<int:trade_id>")
@login_required
def trade_detail(trade_id):
    trade = db.get_trade_by_id(trade_id)
    if not trade:
        flash("Trade not found.")
        return redirect(url_for("trades.trades_page"))
    players = db.get_trade_players(trade_id)
    votes   = db.get_trade_votes(trade_id)
    user    = get_current_user()
    my_team_id   = user["fantasy_team_id"] if user else None
    can_respond  = (my_team_id == trade["receiving_team_id"] and trade["status"] == "pending")
    eligible_vote = (
        my_team_id and
        trade["status"] == "accepted" and
        my_team_id not in (trade["offering_team_id"], trade["receiving_team_id"]) and
        not db.has_voted(trade_id, my_team_id)
    )
    veto_count = sum(1 for v in votes if v["vote"] == "veto")
    return render_template("trade_detail.html", trade=trade, players=players,
                           votes=votes, can_respond=can_respond,
                           eligible_vote=eligible_vote, veto_count=veto_count,
                           veto_threshold=trade_engine.VETO_THRESHOLD,
                           current_user_is_admin=bool(user and user["is_admin"]))


@trades_bp.route("/trades/<int:trade_id>/respond", methods=["POST"])
@login_required
def trade_respond(trade_id):
    user = get_current_user()
    if not user or not user["fantasy_team_id"]:
        flash("No team assigned.")
        return redirect(url_for("trades.trade_detail", trade_id=trade_id))
    accept = request.form.get("action") == "accept"
    ok, err = trade_engine.respond_to_trade(trade_id, user["fantasy_team_id"], accept)
    flash("Trade accepted — veto window open for 24 hours." if (ok and accept)
          else "Trade rejected." if ok else err)
    return redirect(url_for("trades.trade_detail", trade_id=trade_id))


@trades_bp.route("/trades/<int:trade_id>/veto", methods=["POST"])
@login_required
def trade_veto(trade_id):
    user = get_current_user()
    if not user or not user["fantasy_team_id"]:
        flash("No team assigned.")
        return redirect(url_for("trades.trade_detail", trade_id=trade_id))
    vote = request.form.get("vote", "approve")
    ok, err = trade_engine.cast_veto_vote(trade_id, user["fantasy_team_id"], vote)
    flash(f"Vote cast: {vote}." if ok else err)
    return redirect(url_for("trades.trade_detail", trade_id=trade_id))
