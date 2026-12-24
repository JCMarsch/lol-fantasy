"""Trades between two managers.

Only the agreed functions stand here, so that other files can already refer to them.
Package T fills them in (release 2). The trades of the old app are in legacy_trades.py.
"""


def complete_due(league_id, now):
    """For the job: complete accepted trades whose time to object is over."""
    raise NotImplementedError("trades.complete_due is built in package T.")


def force(league_id, trade_id, user_id, why, now):
    """The commissioner puts a trade through. Logged with the reason."""
    raise NotImplementedError("trades.force is built in package T.")
