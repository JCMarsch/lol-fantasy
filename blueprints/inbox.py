"""The inbox: messages from all your leagues in one list. They are written with services/notify.py."""

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

import clock
import helpers
from blueprints._league import login_required
from database import messages, users

bp = Blueprint("inbox", __name__)

ON_A_PAGE = 40


def _now():
    return helpers.utc_text(clock.now_utc())


@bp.get("/inbox")
@login_required
def index():
    found = messages.latest(g.user["id"], ON_A_PAGE + 1, helpers.whole_number(request.args.get("before")))
    shown = found[:ON_A_PAGE]
    return render_template("inbox/index.html", new=[one for one in shown if not one["read_at"]],
                           earlier=[one for one in shown if one["read_at"]], unread_in_all=helpers.unread(),
                           newest=shown[0]["id"] if shown else 0, older=shown[-1]["id"] if len(found) > ON_A_PAGE else None)


@bp.get("/inbox/<int:notification_id>")
@login_required
def open_message(notification_id):
    """Marks it as read and goes to the page it is about."""
    message = messages.one_of(g.user["id"], notification_id)
    if message is None:
        abort(404)                                       # also for somebody else's
    messages.mark_read(g.user["id"], notification_id, _now())
    if message["league_id"] and not users.membership(message["league_id"], g.user["id"]):
        flash("You aren't in that league any more.", "warn")
        return redirect(url_for("inbox.index"))
    return redirect(_our_page(message["link"]) or url_for("inbox.index"))


def _our_page(link):
    """The address if it is a page of this site. Links are written by our own code; this is for the day it has a mistake."""
    is_ours = link and link.startswith("/") and not link.startswith(("//", "/\\"))
    return link if is_ours else None


@bp.post("/inbox/read")
@login_required
def read_all():
    messages.mark_all_read(g.user["id"], helpers.whole_number(request.form.get("newest")) or 0, _now())
    return redirect(url_for("inbox.index"))
