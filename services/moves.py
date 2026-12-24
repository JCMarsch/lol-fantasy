"""Adding, claiming and dropping players.

Only the agreed functions stand here, so that other files can already refer to them.
Package C fills them in; the claim run comes with package W in release 2.
"""


def request(league_id, team_id, add, drop, user_id, now):
    """One manager asks to add and/or drop an item. The one entry point for all of his moves."""
    raise NotImplementedError("moves.request is built in package C.")


def run_queued(league_id, now):
    """For the job: play out the moves that waited for rosters to unlock."""
    raise NotImplementedError("moves.run_queued is built in package C.")


def run_claims(league_id, now):
    """For the job: settle the claims that are due, in waiver order."""
    raise NotImplementedError("moves.run_claims is built in package W.")
