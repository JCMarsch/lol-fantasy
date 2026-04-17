"""Shared team-name aliases: lolesports / Riot display names <-> Oracle's Elixir short names.

Used by fetcher.py (for team logo lookups) and lolesports_schedule.py
(to normalise scheduled-match team names to the form used in game_results.team_name).
Lookups are case-insensitive — the lolesports API occasionally ships team names in
ALL CAPS or otherwise stylised forms ("kt Rolster", "NONGSHIM RED FORCE").
"""

# Riot API full names → Oracle's Elixir short names (and back, for some).
TEAM_ALIASES = {
    # LCK
    "Gen.G":               "Gen G",
    "Gen G":               "Gen.G",
    "Gen":                 "Gen.G",
    "Gen.G Esports":       "Gen.G",
    "Hanwha Life Esports": "HLE",
    "KT Rolster":          "KT",
    "kt Rolster":          "KT",
    "Dplus KIA":           "DK",
    "DN SOOPers":          "DK",
    "DN Freecs":           "DK",
    "BNK FearX":           "BNK Fearless",
    "BNK FEARX":           "BNK Fearless",
    "Nongshim RedForce":   "NS",
    "NONGSHIM RED FORCE":  "NS",
    "Kwangdong Freecs":    "KDF",
    "HANJIN BRION":        "BRO",
    "Hanjin BRION":        "BRO",
    "KIWOOM DRX":          "DRX",
    # LCS
    "Cloud9":              "C9",
    "Team Liquid":         "TL",
    "100 Thieves":         "100T",
    "FlyQuest":            "FLY",
    # LEC
    "G2 Esports":          "G2",
    "Fnatic":              "FNC",
    "Team Vitality":       "VIT",
    "SK Gaming":           "SK",
    "Team BDS":            "BDS",
    "Karmine Corp":        "KC",
    # LPL
    "JDG Intel Esports Club": "JDG",
    "Bilibili Gaming":     "BLG",
    "EDward Gaming":       "EDG",
    "Top Esports":         "TES",
    "Weibo Gaming":        "WBG",
    "NingBoStar TT":       "TT",
    "LNG Esports":         "LNG",
    "Royal Never Give Up": "RNG",
    "Oh My God":           "OMG",
    "FunPlus Phoenix":     "FPX",
    "Invictus Gaming":     "IG",
}

_LOWER_ALIASES = {k.lower(): v for k, v in TEAM_ALIASES.items()}


def to_oe_name(name: str) -> str:
    """Return the Oracle's Elixir short name for a team, or the input if no alias is known."""
    if not name:
        return name
    return _LOWER_ALIASES.get(name.lower(), name)
