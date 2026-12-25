"""The sentences at the top of a page, made from the numbers.

Nothing here reads the database: numbers and names go in, a sentence comes out. So every sentence can be
tested for every case: level scores, no points at all, nobody in a slot, no opponent.

The differences in the text are taken between the rounded figures that stand on the page, so a reader who
subtracts them gets the same answer. `who` is a manager's name, or "You".
"""

from helpers import ordinal, pts


def gap_of(ours, theirs):
    """The difference between two scores as they are shown, with one figure after the point."""
    return round(round(ours or 0, 1) - round(theirs or 0, 1), 1)


def listing(names, most=3, what="players"):
    """["Doran", "Kanavi", "Oner"] -> "Doran, Kanavi and Oner". Of more than `most` only the number is said."""
    if len(names) > most:
        return f"{len(names)} {what}"
    if len(names) < 2:
        return "".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


def _s(who, verb):
    """"You lead", "Priya leads"."""
    return f"{who} {verb}" if who == "You" else f"{who} {verb}s"


# ── A matchup ────────────────────────────────────────────────────────────────

def matchup(state, ours, theirs, winner=None, playoff=False, last_match=False):
    """The headline of a matchup. ours and theirs are {"who", "points", "projected", "left"}, and `ours` is the
    side on the left: you, if you play in it. winner: "ours", "theirs" or None for a draw, once it is final.
    last_match: the final of the playoffs."""
    now = gap_of(ours["points"], theirs["points"])
    then = gap_of(ours["projected"], theirs["projected"])
    if state in ("open", "locked"):
        return _before(ours, theirs, then)
    if state == "in play":
        return _live(ours, theirs, now, then)
    if state == "provisional":
        return _standing(ours, theirs, now)
    return _final(ours, theirs, now, winner, playoff, last_match)


def _before(ours, theirs, gap):
    if not ours["projected"] and not theirs["projected"]:
        return f"{ours['who']} against {theirs['who']}" if ours["who"] != "You" else f"You play {theirs['who']}"
    if gap == 0:
        return "Projected to finish level"
    if ours["who"] == "You":
        return f"Projected to {'win' if gap > 0 else 'lose'} by {pts(abs(gap))}"
    better = ours if gap > 0 else theirs
    return f"{better['who']} is projected to win by {pts(abs(gap))}"


def _standing(ours, theirs, gap):
    """How it stands, without a look ahead."""
    if gap == 0:
        return "Level"
    if ours["who"] == "You":
        return f"You lead by {pts(gap)}" if gap > 0 else f"{pts(-gap)} behind"
    better = ours if gap > 0 else theirs
    return f"{_s(better['who'], 'lead')} by {pts(abs(gap))}"


def _live(ours, theirs, now, then):
    """How it stands and how it is projected to end. "and" if both say the same, "but" if they do not."""
    standing = _standing(ours, theirs, now)
    if not ours["left"] and not theirs["left"]:
        return f"{standing}, with nobody left to play"
    same_way = (now > 0) == (then > 0) and (now < 0) == (then < 0)
    joined = " and" if same_way else ", but"

    if ours["who"] == "You":
        ending = "finish level" if then == 0 else f"{'win' if then > 0 else 'lose'} by {pts(abs(then))}"
        return f"{standing}{joined} {'are ' if now > 0 else ''}projected to {ending}"
    if then == 0:
        return f"{standing}{joined} {'' if now == 0 else 'it is '}projected to finish level"
    better = "" if same_way else (ours if then > 0 else theirs)["who"] + " "
    return f"{standing}{joined} {better}is projected to win by {pts(abs(then))}"


def _final(ours, theirs, gap, winner, playoff, last_match):
    if winner is None:
        return f"A draw, {pts(ours['points'])} each"
    best = ours if winner == "ours" else theirs
    if last_match:
        return f"{best['who']} won the league"
    if ours["points"] == theirs["points"] and playoff:
        if best["who"] == "You" or ours["who"] != "You":
            return f"Level, and {'you go' if best['who'] == 'You' else best['who'] + ' goes'} through as the better seed"
        return f"Level, but {best['who']} goes through as the better seed"
    by = f"by {pts(abs(gap))}" if gap else "by less than 0.1"
    if ours["who"] == "You":
        return f"You {'won' if winner == 'ours' else 'lost'} {by}"
    return f"{best['who']} won {by}"


def matchup_more(state, ours, theirs, week, say_time, others=(), gaps=False):
    """The sentence under it.

    week      {"first_start", "locks_at", "matches", "waiting", "next"}, and "opens_at" if rosters are still locked.
              waiting = how many series have no result yet. next = the next match for this matchup: {"start", "ours",
              "theirs", "begun", "games"} with the names of the players in it and how many of its games are
              counted, or None.
    say_time  turns a UTC time into the reader's own
    others    this week's points of all the teams that neither side played
    gaps      True if some statistics are missing
    """
    if state in ("open", "locked"):
        return _first_match(state, week, say_time)
    if state == "in play":
        return _who_is_next(ours, theirs, week, say_time)
    if state == "provisional":
        if week["waiting"]:
            return f"Waiting for the results of {week['waiting']} more series. After that it is final."
        return "Every series is counted. The result becomes final at the next check."
    sentences = [_luck(ours, others)] if others else []
    sentences.append("Some statistics are missing, so it can still change." if gaps
                     else "This is the result unless a correction comes in.")
    return " ".join(sentences)


def _first_match(state, week, say_time):
    if not week["matches"]:
        return "No matches are known for this week yet."
    first = f"First series {say_time(week['first_start'])}." if week["first_start"] else "The times are not known yet."
    if state == "locked":
        return f"Rosters are locked. {first}"
    if week["locks_at"] and week.get("opens_at"):
        return f"Rosters open again {say_time(week['opens_at'])} and lock {say_time(week['locks_at'])}. {first}"
    if week["locks_at"]:
        return f"Rosters lock {say_time(week['locks_at'])}. {first}"
    return f"Nothing played yet. {first}"


def _who_is_next(ours, theirs, week, say_time):
    if not ours["left"] and not theirs["left"]:
        if week["waiting"]:
            return "The matches that are left change nothing here."
        return "The result becomes final when the week is over."
    match = week["next"]
    if match["ours"]:
        owner, names = ours, match["ours"]
    else:
        owner, names = theirs, match["theirs"]
    of_whom = "" if owner["who"] == "You" else f" for {owner['who']}"
    play = "plays" if len(names) == 1 else "play"
    if match["begun"]:
        started = f"started {say_time(match['start'])}" if match["start"] else "started"
        text = f"{listing(names)} {started}{of_whom}. That match is not {'fully ' if match.get('games') else ''}counted yet."
    elif not match["start"]:
        text = f"{listing(names)} still {play}{of_whom}. The time is not known yet."
    else:
        text = f"{listing(names)} {play} next{of_whom}, {say_time(match['start'])}."
    for one_side in (ours, theirs):
        if not one_side["left"]:
            text += f" {one_side['who']} {'have' if one_side['who'] == 'You' else 'has'} nobody left."
    return text


def _luck(ours, others):
    """How your score compares with the teams you did not play. `others` never holds the opponent."""
    beaten = sum(ours["points"] > points for points in others)
    whose, you = ("Your score", "you") if ours["who"] == "You" else (f"{ours['who']}'s score", "they")
    if len(others) == 1:
        return f"{whose} would {'' if beaten else 'not '}have beaten the one team {you} did not play."
    if beaten == len(others):
        which = "both teams" if beaten == 2 else f"all {beaten} teams"
    elif beaten == 0:
        which = "neither of the two teams" if len(others) == 2 else f"none of the {len(others)} teams"
    else:
        which = f"{beaten} of the {len(others)} teams"
    return f"{whose} would have beaten {which} {you} did not play."


# ── A week without a matchup ─────────────────────────────────────────────────

def week_alone(why, week_name, next_name=""):
    """Two sentences for somebody who plays nobody this week. next_name = the week after it.
    why: "bye", "out", "through" (they skip this round), "early" (the teams of this round are not known), "opponent"
    (only your opponent is not known), "watching" or "none" (never drawn)."""
    return {
        "bye": (f"You have a bye in {in_a_sentence(week_name)}",
                "There is an odd number of teams, so one sits out each week. A bye does not count in the table."),
        "through": (f"You go straight to {_the(next_name)}", "The best of the table skip this round. The others play it."),
        "opponent": (f"Nobody knows yet who you play in {_the(week_name)}",
                     "The place is filled in when the round before it is final."),
        "out": (f"You are not in {_the(week_name)}", "Your season ended before this round."),
        "early": (f"Nobody knows yet who plays in {_the(week_name)}",
                  "The teams are filled in when the round before it is final."),
        "watching": (week_name, "You have no team in this league, so here are all the matchups."),
        "none": (week_name, "There are no matchups this week."),
    }[why]


def _the(week_name):
    """"the final", but "week 9"."""
    has_number = any(letter.isdigit() for letter in week_name)
    return in_a_sentence(week_name) if has_number else f"the {in_a_sentence(week_name)}"


def in_a_sentence(week_name):
    """The name of a week inside a sentence: "week 6", "semi-finals"."""
    return week_name[:1].lower() + week_name[1:]


# ── A place in the table ─────────────────────────────────────────────────────

def place(table, team_id):
    """"You're 3rd" or "You're level in 3rd"."""
    return f"You're {_place(table, team_id)}"


def place_at_the_end(table, team_id):
    """"You finished 3rd"."""
    return f"You finished {_place(table, team_id)}"


def _place(table, team_id):
    mine = _row(table, team_id)
    shared = sum(row["place"] == mine["place"] for row in table) > 1
    return f"{'level in ' if shared else ''}{ordinal(mine['place'])}"


def table_now(table, team_id, places, played, is_closed=False):
    """The headline of the table. places: how many go through to the playoffs, 0 for none.
    played: is there any result yet? is_closed: every regular week is final, so nobody can move any more."""
    if not table:
        return "No teams yet"
    if not played:
        return "All level before the first result"
    if team_id is None:
        leaders = [row["name"] for row in table if row["place"] == 1]
        return f"{listing(leaders, what='teams')} {'leads' if len(leaders) == 1 else 'lead'} the table"
    if not places:
        return f"{place(table, team_id)} of {len(table)}"
    inside = team_id in [row["team_id"] for row in table[:places]]
    if is_closed:
        return f"{place_at_the_end(table, team_id)}, {'in' if inside else 'outside'} the playoffs"
    return f"{place(table, team_id)}, {'in' if inside else 'outside'} the playoff places"


def running_table(table, team_id):
    """The sentence under the headline of a running table: how far up and down it is."""
    mine = _row(table, team_id)
    if mine is None or len(table) < 2:
        return ""
    above = [row for row in table if row["points"] > mine["points"]]
    below = [row for row in table if row["points"] < mine["points"]]
    level = [row for row in table if row["points"] == mine["points"] and row is not mine]
    parts = []
    if above:
        parts.append(f"{_far(above[-1], mine)} behind {above[-1]['who']}")
    if level:
        parts.append(f"level with {listing([row['who'] for row in level], what='others')}")
    if below:
        parts.append(f"{_far(mine, below[0])} ahead of {below[0]['who']}")
    text = listing(parts)
    return text[0].upper() + text[1:] + "."


def _far(better, worse):
    gap = gap_of(better["points"], worse["points"])
    return pts(gap) if gap else "less than 0.1"


def what_if(opponent, win, lose):
    """What this week's matchup means for your place. All other matchups are taken as projected, and the
    sentence says so."""
    if win == lose:
        return f"If the other matchups go as projected, you'd be {ordinal(win)} whether you beat {opponent} or not."
    return (f"If the other matchups go as projected: beat {opponent} and you'd be {ordinal(win)}, "
            f"lose and you'd be {ordinal(lose)}.")


def projected_place(table, team_id, week_name, places=0):
    """The headline of the table "as projected"."""
    if team_id is None:
        return f"The table if {in_a_sentence(week_name)} ends as projected"
    where = _place(table, team_id)
    inside = team_id in [row["team_id"] for row in table[:places]]
    playoffs = f", {'in' if inside else 'outside'} the playoff places," if places else ""
    return f"You'd be {where}{playoffs} if {in_a_sentence(week_name)} ends as projected"


def who_you_meet(now, following, starts):
    """The line under "Fixtures": "Tom now. Beth next, from Wed 19 May." now and following are names, "bye" or ""."""
    text = "A bye now." if now == "bye" else f"{now} now." if now else ""
    if following == "bye":
        text += f" A bye next, from {starts}."
    elif following:
        text += f" {following} next, from {starts}."
    return text.strip()


def finished(table, team_id, champion_id):
    """The headline once there is a champion, or once the season is over without one."""
    names = {row["team_id"]: row["who"] for row in table}
    if champion_id is None:
        leaders = [row["who"] for row in table if row["place"] == 1]
        return f"{listing(leaders, what='teams')} finished level at the top" if len(leaders) > 1 else "The season is over"
    if champion_id == team_id:
        return "You won the league"
    return f"{names.get(champion_id, 'Somebody else')} won the league"


def _row(table, team_id):
    return next((row for row in table if row["team_id"] == team_id), None)
