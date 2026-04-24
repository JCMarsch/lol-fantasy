"""Shared SQL fragments for the database package."""


# Canonical LoL roster order: Top, Jungle, Mid, ADC, Support, Flex, Team.
_SLOT_ORDER_CASE = (
    "CASE {col} WHEN 'Top' THEN 0 WHEN 'Jungle' THEN 1 WHEN 'Mid' THEN 2 "
    "WHEN 'ADC' THEN 3 WHEN 'Support' THEN 4 WHEN 'Flex' THEN 5 "
    "WHEN 'Team' THEN 6 ELSE 99 END"
)
