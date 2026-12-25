"""Who is in a league: invites, joining, who runs it, and which team is whose."""

import secrets
from datetime import datetime, timedelta

from database import connection as db
from database import leagues as store
from database import users
from helpers import free_colours, next_colour, utc_text
from services import draft
from services.leagues import LONGEST_TEAM_NAME, MOST_TEAMS, LeagueError, clean_name

LINK_DAYS = 30
VISITS = 50                                              # how many people one link lets into a finished league


# ── Invites ──────────────────────────────────────────────────────────────────

def invite_link(league_id, team_id, user_id, now):
    """The token of the link that works now. One is made if there is none.

    team_id = take over this team. None = start a new team, or in a finished league only look around.
    """
    with db.transaction():
        for invite in store.open_invites(league_id, now):
            if invite["fantasy_team_id"] == team_id:
                return invite["token"]
        return new_invite(league_id, team_id, user_id, now)


def new_invite(league_id, team_id, user_id, now):
    """A fresh link. The old one for the same team stops working. Returns its token."""
    with db.transaction():
        league = users.league(league_id)
        teams = {team["id"] for team in users.teams_in(league_id)}
        if team_id is not None and team_id not in teams:
            raise LeagueError({"team": "That team isn't in this league."})
        if team_id is None and league["status"] in ("drafting", "active"):
            raise LeagueError({"team": "New teams can't join any more. You can still hand over a team that nobody manages."})
        uses = 1 if team_id else VISITS if league["status"] == "complete" else MOST_TEAMS
        store.end_invites(league_id, team_id)
        token = secrets.token_urlsafe(16)
        store.add_invite(token, league_id, team_id, user_id, _days_later(now, LINK_DAYS), uses)
        return token


def _days_later(now, days):
    return utc_text(datetime.fromisoformat(now.replace("Z", "+00:00")) + timedelta(days=days))


def look_at(token, user_id, now):
    """What a link is good for: {"does": ..., "league": row or None, "team": row or None}

    does = "new team", "take over", "look", or why it can't be used: "gone", "full", "started", "already in".
    The league is only named to somebody the link really lets in, or who is in it anyway.
    """
    def answer(does, league=None, team=None):
        return {"does": does, "league": league, "team": team}

    invite = store.invite(token)
    if invite is None:
        return answer("gone")
    league = users.league(invite["league_id"])
    if invite["expires_at"] <= now or invite["uses_left"] < 1:
        # Somebody who taps twice has used the link up with the first tap, and is in.
        member = users.membership(league["id"], user_id)
        return answer("already in", league) if member and member["fantasy_team_id"] else answer("gone")
    teams = users.teams_in(league["id"])
    member = users.membership(league["id"], user_id)

    if invite["fantasy_team_id"]:
        is_managed = invite["fantasy_team_id"] in [one["fantasy_team_id"] for one in store.members(league["id"])]
        if member and (is_managed or member["fantasy_team_id"]):
            return answer("already in", league)
        if is_managed:
            return answer("gone")
        return answer("take over", league, next(team for team in teams if team["id"] == invite["fantasy_team_id"]))
    if member and (member["fantasy_team_id"] or league["status"] != "setup"):
        return answer("already in", league)
    if league["status"] == "complete":
        return answer("look", league)
    if league["status"] != "setup":
        return answer("started")
    if len(teams) >= league["max_teams"]:
        return answer("full")
    return answer("new team", league)


def join(token, user_id, team_name, now):
    """Take the place that the link offers. Returns the league's id.

    Sending the form twice is harmless: the second time the person is in already.
    """
    with db.transaction():
        invite = look_at(token, user_id, now)
        if invite["does"] == "already in":
            return invite["league"]["id"]
        if invite["league"] is None:
            raise LeagueError({"link": "This link doesn't work any more."})

        league_id, team_id = invite["league"]["id"], None
        if invite["does"] == "take over":
            team_id = invite["team"]["id"]
        elif invite["does"] == "new team":
            team_id = add_team(league_id, team_name)
        if users.membership(league_id, user_id):         # somebody who had no team until now
            store.set_team_of(league_id, user_id, team_id)
        else:
            store.add_member(league_id, user_id, "manager", team_id, now)
        store.use_invite(league_id, token)
        return league_id


# ── Teams ────────────────────────────────────────────────────────────────────

def add_team(league_id, name):
    """Before the draft only. Returns its id."""
    with db.transaction():
        league = users.league(league_id)
        if league["status"] != "setup":
            raise LeagueError({"team_name": "New teams can only join before the draft."})
        name = clean_name(name, LONGEST_TEAM_NAME, "team_name", "A team's name")
        if store.team_named(league_id, name):
            raise LeagueError({"team_name": "Another team in this league already has that name."})
        teams = users.teams_in(league_id)
        if len(teams) >= league["max_teams"]:
            raise LeagueError({"team_name": f"All {league['max_teams']} places are taken."})
        return store.add_team(league_id, name, next_colour(teams))


def save_own_team(league_id, team_id, name, colour):
    """A manager's own team: its name, and the colour of its crest. Nobody can take a colour that another team wears."""
    with db.transaction():
        teams = users.teams_in(league_id)
        if colour not in free_colours(teams, team_id):
            raise LeagueError({"colour": "Another team wears that colour now. Choose one of these."})
        _save_names(league_id, {team["id"]: team for team in teams}, {team_id: name})
        store.set_colour(league_id, team_id, colour)


def delete_team(league_id, team_id):
    """Before the draft only. The person who had it stays in the league, without a team."""
    with db.transaction():
        if users.league(league_id)["status"] != "setup":
            raise LeagueError({"team": "The draft is set up with this team. You can give it to somebody else instead."})
        if team_id not in [team["id"] for team in users.teams_in(league_id)]:
            raise LeagueError({"team": "That team isn't in this league."})
        store.delete_team(league_id, team_id)
        lobby = draft.real_draft(league_id)
        if lobby:
            store.close_seat_gaps(league_id, lobby["id"])


def save_teams(league_id, names, managers):
    """All teams at once, so that two people can swap.

    names    = {team id: its name}, empty in a finished league, where names can't change
    managers = {team id: user id, or None for nobody}
    """
    with db.transaction():
        teams = {team["id"]: team for team in users.teams_in(league_id)}
        people = {member["user_id"] for member in store.members(league_id)}
        chosen = [user_id for user_id in managers.values() if user_id is not None]
        if set(names) - set(teams) or set(managers) - set(teams) or set(chosen) - people:
            raise LeagueError({"teams": "Somebody or something on this form isn't in the league any more. Look again."})
        if len(set(chosen)) < len(chosen):
            raise LeagueError({"teams": "Each person can have one team only."})
        _save_names(league_id, teams, names)

        for member in store.members(league_id):          # everybody lets go first
            if member["fantasy_team_id"] in managers:
                store.set_team_of(league_id, member["user_id"], None)
        for team_id, user_id in managers.items():
            if user_id is not None:
                store.set_team_of(league_id, user_id, team_id)


def _save_names(league_id, teams, names):
    names = {team_id: clean_name(name, LONGEST_TEAM_NAME if name != teams[team_id]["name"] else 40, f"name-{team_id}", "A team's name")
             for team_id, name in names.items()}
    changed = {team_id: name for team_id, name in names.items() if name != teams[team_id]["name"]}
    after = [names.get(team_id, team["name"]).lower() for team_id, team in teams.items()]
    for team_id, name in changed.items():
        if after.count(name.lower()) > 1:
            raise LeagueError({f"name-{team_id}": "Two teams can't have the same name."})
    for team_id in changed:                              # step aside first, so that two teams can swap names
        store.rename_team(league_id, team_id, f"team {team_id} {secrets.token_hex(4)}")
    for team_id, name in changed.items():
        store.rename_team(league_id, team_id, name)


# ── People ───────────────────────────────────────────────────────────────────

def set_role(league_id, user_id, role):
    with db.transaction():
        _in_the_league(league_id, user_id)
        if role != "commissioner":
            _not_the_last_one(league_id, user_id)
        store.set_role(league_id, user_id, role)


def remove(league_id, user_id):
    """They are out at the next click. Their team stays, with its players and points, for somebody else."""
    with db.transaction():
        _in_the_league(league_id, user_id)
        _not_the_last_one(league_id, user_id)
        store.remove_member(league_id, user_id)


def _in_the_league(league_id, user_id):
    if not users.membership(league_id, user_id):
        raise LeagueError({"user": "They aren't in this league."})


def _not_the_last_one(league_id, user_id):
    others = [one for one in store.members(league_id) if one["role"] == "commissioner" and one["user_id"] != user_id]
    if not others:
        raise LeagueError({"role": "Somebody has to run the league. Make somebody else an admin first."})
