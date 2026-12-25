"""The addresses of the 2026 app, for old links and bookmarks. Each leads to the page that has taken its place.

The old app had one league, so its addresses name none. Here they mean your last league: the one that is running, or
the newest if none is. An address about one thing (a trade, a player, a team) leads to the first of your leagues
that has it. Somebody who is not signed in has to do that first, and somebody without a league gets the list of
leagues. The old forms are gone: only what could be opened as a page is here.
"""

from flask import Blueprint, g, redirect, request, url_for

import helpers
from blueprints._league import login_required
from database import old_addresses as old
from database import trades as stored_trades
from services import trades

bp = Blueprint("redirects", __name__)

# Old address: the page of a league that shows the same now.
PAGES = {
    "/my-team": "team.index",
    "/current-matchup": "week.index",
    "/scores": "week.index",
    "/schedule": "table.fixtures",
    "/playoffs": "table.fixtures",
    "/power-rankings": "table.index",
    "/recap": "table.index",
    "/lck": "matches.index",
    "/lck/schedule": "matches.index",
    "/lck/standings": "matches.index",
    "/waivers": "moves.index",
    "/trades": "moves.index",                            # moves and trades are one page
    "/draft": "draft.room",
    "/draft/queue": "draft.room",
    "/draft/recap": "draft.room",
}

# Only the league's admin can open these.
ADMIN_PAGES = {
    "/admin": "manage.index",
    "/admin/settings": "manage.index",
    "/admin/league-settings": "manage.rules",
    "/draft/setup": "manage.draft",
}


def _go(league, endpoint, **values):
    return redirect(url_for(endpoint, league_id=league["id"], **values))


def _first_with(find):
    """(league, what was found) for the first of your leagues in which find(league) finds something, else (None, None)."""
    for league in helpers.my_leagues():
        found = find(league)
        if found:
            return league, found
    return None, None


def _to_last_league(endpoint, **values):
    leagues = helpers.my_leagues()
    return _go(leagues[0], endpoint, **values) if leagues else redirect(url_for("leagues.index"))


# ── Addresses that are the same for everybody ────────────────────────────────

@login_required
def page():
    return _to_last_league(PAGES[request.url_rule.rule])


@login_required
def admin_page():
    """The site admin's own pages, for somebody who runs the site and no league. Anybody else starts at the front page."""
    league = next((one for one in helpers.my_leagues() if one["role"] == "commissioner"), None)
    if league:
        return _go(league, ADMIN_PAGES[request.url_rule.rule])
    return redirect(url_for("site.index" if g.user["is_site_admin"] else "auth.home"))


for address in PAGES:
    bp.add_url_rule(address, view_func=page)
for address in ADMIN_PAGES:
    bp.add_url_rule(address, view_func=admin_page)


@bp.get("/account")
@login_required
def account():
    return redirect(url_for("auth.account"))


@bp.get("/notifications")
@login_required
def notifications():
    return redirect(url_for("inbox.index"))


# ── Addresses about one thing ────────────────────────────────────────────────

@bp.get("/players")
@login_required
def players():
    role = request.args.get("role")
    return _to_last_league("players.index", role=role or None)


@bp.get("/player/<name>")
@login_required
def player(name):
    league, player_id = _first_with(lambda one: old.player_named(one["id"], name))
    if league:
        return _go(league, "players.show", player_id=player_id)
    return _to_last_league("players.index", q=name[:40], who="all")


@bp.get("/pro-team/<name>")
@login_required
def pro_team(name):
    league, pro_team_id = _first_with(lambda one: old.pro_team_named(one["id"], name))
    if league:
        return _go(league, "players.pro_team", pro_team_id=pro_team_id)
    return _to_last_league("players.index", role="Team", who="all")


@bp.get("/team/<name>")
@login_required
def team(name):
    league, team_id = _first_with(lambda one: old.team_named(one["id"], name))
    if league:
        return _go(league, "team.show", team_id=team_id)
    return _to_last_league("table.index")


@bp.get("/matchup/<int:matchup_id>")
@login_required
def matchup(matchup_id):
    league, found = _first_with(lambda one: old.matchup(one["id"], matchup_id))
    if league:
        return _go(league, "week.one_matchup", week_no=found["week_no"], matchup_id=matchup_id)
    return _to_last_league("week.index")


@bp.get("/trades/<int:trade_id>")
@login_required
def trade(trade_id):
    """An offer between two others is private, here as well."""
    def find(league):
        found = stored_trades.trade(league["id"], trade_id)
        return found if found and trades.may_see(found, league["fantasy_team_id"]) else None
    league, _ = _first_with(find)
    if league:
        return _go(league, "trades.show", trade_id=trade_id)
    return _to_last_league("moves.index")


@bp.get("/trades/offer")
@login_required
def offer():
    """Only somebody with a team can offer a trade."""
    leagues = helpers.my_leagues()
    if not leagues or not leagues[0]["fantasy_team_id"]:
        return _to_last_league("moves.index")
    return _to_last_league("trades.new", **{"with": helpers.whole_number(request.args.get("team_id"))})


@bp.get("/lck/game/<path:game_name>")
@login_required
def game(game_name):
    league, series_id = _first_with(lambda one: old.series_of_game(one["id"], game_name))
    if league:
        return _go(league, "matches.series", series_id=series_id)
    return _to_last_league("matches.index")
