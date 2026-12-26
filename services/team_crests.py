"""Changing how a team's crest looks. crests.py says what a built one may have in it and draws all of them.

A team has a recipe, a picture, both or nothing. The picture is what people see. Taking it off gives back what was
there before it: the recipe, or the usual crest. Building a new one, or going back to the usual one, ends the picture.

by_admin: the person who runs the league, when they do it to the team of somebody else. Then it goes into the history,
and the team's manager gets a message.
"""

import hashlib
import json

import crests
from database import connection as db
from database import leagues as store
from database import users
from services import crest_pictures, notify
from services.leagues import LeagueError


def save_recipe(league_id, team_id, recipe, now, by_admin=None):
    try:
        recipe = crests.check(recipe)
    except crests.CrestError as error:
        raise LeagueError({"crest": str(error)}) from None
    with db.transaction():
        team = _team(league_id, team_id)
        store.save_crest(league_id, team_id, json.dumps(recipe))
        _say(team, "gave {} a new crest.", now, by_admin)


def save_picture(league_id, team_id, data, now, by_admin=None):
    try:
        picture, ending = crest_pictures.clean(data)
    except crest_pictures.PictureError as error:
        raise LeagueError({"picture": str(error)}) from None
    # From what is in it, so another picture has another address, and a browser may keep each one for good.
    file_name = f"{hashlib.sha256(picture).hexdigest()[:16]}.{ending}"
    with db.transaction():
        team = _team(league_id, team_id)
        store.save_crest(league_id, team_id, team["crest_recipe"], picture, file_name)
        _say(team, "gave {} a picture as its crest.", now, by_admin)


def take_picture_off(league_id, team_id, now, by_admin=None):
    with db.transaction():
        team = _team(league_id, team_id)
        if not team["crest_picture"]:                    # the form was sent twice
            return
        if team["crest_recipe"]:
            store.save_crest(league_id, team_id, team["crest_recipe"])
        else:
            store.delete_crest(league_id, team_id)
        _say(team, "took the picture off the crest of {}.", now, by_admin)


def back_to_usual(league_id, team_id, now, by_admin=None):
    with db.transaction():
        team = _team(league_id, team_id)
        if not team["crest_picture"] and not team["crest_recipe"]:
            return
        store.delete_crest(league_id, team_id)
        _say(team, "gave {} its first crest back.", now, by_admin)


def picture(league_id, team_id, file_name):
    """(the bytes, what they are), or None if this team does not wear this picture."""
    stored = store.crest(league_id, team_id)
    if stored is None or stored["file_name"] != file_name or file_name is None:
        return None
    return stored["picture"], crest_pictures.KINDS[file_name.rsplit(".", 1)[1]]


def _team(league_id, team_id):
    team = next((one for one in users.teams_in(league_id) if one["id"] == team_id), None)
    if team is None:
        raise LeagueError({"crest": "That team isn't in this league."})
    if users.league(league_id)["status"] == "complete":
        raise LeagueError({"crest": "This season is over, so its crests stay as they are."})
    return team


def _say(team, words, now, by_admin):
    if by_admin is None:
        return
    managers = [one["user_id"] for one in store.members(team["league_id"]) if one["fantasy_team_id"] == team["id"]]
    if by_admin in managers:
        return                                           # their own team is nobody else's business
    sentence = words.format(team["name"])
    store.add_log(team["league_id"], by_admin, "crest", sentence[0].upper() + sentence[1:], now)
    notify.send(managers, team["league_id"], "league", f"The league's admin {sentence}", f"/l/{team['league_id']}/your-team/crest")
