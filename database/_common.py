"""Shared SQL fragments for the database package."""

import clock


# Canonical LoL roster order: Top, Jungle, Mid, ADC, Support, Flex, Team.
_SLOT_ORDER_CASE = (
    "CASE {col} WHEN 'Top' THEN 0 WHEN 'Jungle' THEN 1 WHEN 'Mid' THEN 2 "
    "WHEN 'ADC' THEN 3 WHEN 'Support' THEN 4 WHEN 'Flex' THEN 5 "
    "WHEN 'Team' THEN 6 ELSE 99 END"
)


def _sql_now():
    """The current UTC time as text, in the format SQLite's own clock uses.

    Queries take it as a parameter so that they follow clock.py, which tests
    can replace. SQLite's clock cannot be replaced.
    """
    return clock.now_utc().strftime("%Y-%m-%d %H:%M:%S")
