"""The sentences people read in the draft room: why something was refused, and what happened."""

import json

from database import connection as db
from services.draft_board import columns, name_of

REFUSED = {
    "turn_passed": "Too late, that turn is over. Nothing was changed.",
    "not_your_turn": "It is not your turn.",
    "not_their_turn": "That team is not up now.",
    "changed_since": "Not done. The draft was changed in the meantime. Look at the room and try again.",
    "older_choice": "Not saved. Your choice has changed since then.",
    "taken": "That player has just been drafted.",
    "not_available": "That player can't be drafted in this league.",
    "no_slot": "You have no free place for that role.",
    "would_strand_a_team": "Too few players of that role are left. Another team still needs one.",
    "changed_on_another_device": "Your list was changed on another device. Here is the new one.",
    "lobby": "The draft has not started yet.",
    "paused": "The draft is paused.",
    "complete": "The draft is over.",
    "cancelled": "This draft was cancelled.",
    "already_started": "The draft has already started.",
    "pause_first": "Pause the draft first.",
    "nothing_to_undo": "There is no pick to take back.",
    "wrong_teams": "Every team must keep the same number of turns.",
    "no_last_season": "There is no last season to take the order from. Draw it, or set it by hand.",
    "not_enough_teams": "A draft needs at least two teams.",
    "not_enough_players": "There are not enough players for this many teams and places. Choose a shorter roster.",
    "season_started": "The season has already started.",
    "season_over": "This season is over.",
    "no_rules": "The draft has no rules yet. The commissioner sets them first.",
    "not_in_this_draft": "Your team is not in this draft.",
    "no_such_draft": "There is no such draft.",
    "cannot_finish": "The rosters could not be saved. The commissioner can take the last pick back and try again.",
    "nobody_fits": "Nobody who is left fits this team. The commissioner has to look at it.",
    "bad_request": "The page sent something the server does not understand. Please reload it.",
}


def refusal(code, league_id, draft_id, item=None, now=None, names=None):
    """The sentence for an error code. For a taken player it says who has them, and since when.
    names = {team id: what to call it}, as for feed()."""
    if code == "taken" and item:
        player_id, pro_team_id = columns(item)
        row = db.one("""SELECT s.team_id, t.name, s.made_ms FROM draft_selections s
                        JOIN fantasy_teams t ON t.league_id = s.league_id AND t.id = s.team_id
                        WHERE s.league_id = ? AND s.draft_id = ? AND (s.player_id = ? OR s.pro_team_id = ?)""",
                     (league_id, draft_id, player_id, pro_team_id))
        if row:
            who = names[row["team_id"]] if names else row["name"]
            return f"{who} got {name_of(item)}{_ago(now - row['made_ms']) if now else ''}."
    return REFUSED.get(code, code)


def _ago(ms):
    seconds = max(1, ms // 1000)
    if seconds > 60:
        return ""
    return " a second ago" if seconds == 1 else f" {seconds} seconds ago"


# ── The feed ─────────────────────────────────────────────────────────────────

def feed(league_id, draft_id, names=None):
    """Everything worth telling, oldest first: [{"version": 12, "at_ms": ..., "kind": "pick", "text": "..."}]
    names = {team id: what to call it}, if that is not simply the name of the team."""
    teams = names or {row["id"]: row["name"] for row in
                      db.query("SELECT id, name FROM fantasy_teams WHERE league_id = ?", (league_id,))}
    lines = []
    for event in db.query("SELECT * FROM draft_events WHERE league_id = ? AND draft_id = ? ORDER BY version",
                          (league_id, draft_id)):
        text = sentence(event["kind"], json.loads(event["detail"]), teams)
        if text:
            lines.append({"version": event["version"], "at_ms": event["at_ms"], "kind": event["kind"], "text": text})
    return lines


def sentence(kind, detail, teams):
    """One event as a sentence, or None if it is not worth a line."""
    team, name = teams.get(detail.get("team")), detail.get("name")
    if kind in ("pick", "bot_pick"):
        return f"{team} drafted {name}."
    if kind == "autopick" and detail.get("without_manager"):                 # older drafts don't have this word
        return f"{team} has no manager. Drafted {name}, {why(detail)}."
    if kind == "autopick":
        return f"Time ran out for {team}. Drafted {name}, {why(detail)}."
    if kind == "assigned":
        return f"The commissioner drafted {name} for {team}."
    if kind == "undo":
        names = ", ".join(pick["name"] for pick in detail["removed"])
        return f"The commissioner took back {names}. The draft is paused."
    if kind == "stopped":
        return f"The draft has stopped. {REFUSED.get(detail['reason'], detail['reason'])}"
    if kind == "back":
        return f"{team} is back in the room."
    if kind == "autopick_on":
        return f"{team} is away. The server drafts from their list."
    if kind == "autopick_off":
        return f"{team} drafts by hand again."
    if kind == "server_was_down":
        return f"The site was away for {detail['seconds']} seconds. The clock did not run."
    if kind == "more_time":
        return f"The commissioner gave {detail['seconds']} seconds more."
    if kind == "clock_changed":
        return (f"From the next pick on there are {detail['seconds']} seconds." if detail["seconds"]
                else "From the next pick on there is no clock.")
    return {"kick_off": "The draft has started.",
            "pause": "The commissioner paused the draft.",
            "resume": "The draft goes on.",
            "order": "The order is set.",
            "rehearsal": "The commissioner opened a practice draft for everybody.",
            "turns_changed": "The commissioner changed the order of the coming turns.",
            "complete": "The draft is over."}.get(kind)


def why(detail):
    """Why the server took this player, in the words the room uses."""
    if detail["source"] == "chosen":
        return "the player they had selected"
    if detail["source"] == "queue":
        return f"{ordinal(detail['place'])} on their list"
    return "best projected. Nobody on their list was left" if detail["list_used_up"] else "best projected"


def ordinal(number):
    """1st, 2nd, 3rd, 4th, 11th, 21st"""
    ending = "th" if number % 100 in (11, 12, 13) else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{ending}"
