"""Shared team-name aliases: lolesports / Riot display names -> Oracle's Elixir team_name.

Used by fetcher.py (team logo lookups) and lolesports_schedule.py (normalising
scheduled-match team names to the form stored in game_results.team_name and
players.team_name). Lookups are case-insensitive — the lolesports API
occasionally ships team names in ALL CAPS or otherwise stylised forms.

The targets here match the team_name strings observed in Oracle's Elixir CSVs
for the 2026 LCK season (inspected via `SELECT DISTINCT team_name FROM game_results`).
"""

# Lolesports / Riot display name -> Oracle's Elixir team_name.
TEAM_ALIASES = {
    # LCK (2026)
    "T1":                   "T1",
    "Gen.G":                "Gen.G",
    "Gen.G Esports":        "Gen.G",
    "kt Rolster":           "KT Rolster",
    "KT Rolster":           "KT Rolster",
    "Dplus KIA":            "Dplus Kia",
    "Dplus Kia":            "Dplus Kia",
    "DN SOOPers":           "DN SOOPers",
    "Hanwha Life Esports":  "Hanwha Life Esports",
    "HLE":                  "Hanwha Life Esports",
    "Nongshim RedForce":    "Nongshim RedForce",
    "NONGSHIM RED FORCE":   "Nongshim RedForce",
    "HANJIN BRION":         "HANJIN BRION",
    "Hanjin BRION":         "HANJIN BRION",
    "KIWOOM DRX":           "Kiwoom DRX",
    "Kiwoom DRX":           "Kiwoom DRX",
    "BNK FEARX":            "BNK FEARX",
    "BNK FearX":            "BNK FEARX",
    # LCS / LEC / LPL (kept for fetcher.py team-logo lookups)
    "Cloud9":              "C9",
    "Team Liquid":         "TL",
    "100 Thieves":         "100T",
    "FlyQuest":            "FLY",
    "G2 Esports":          "G2",
    "Fnatic":              "FNC",
    "Team Vitality":       "VIT",
    "SK Gaming":           "SK",
    "Team BDS":            "BDS",
    "Karmine Corp":        "KC",
    "JDG Intel Esports Club": "JDG",
    "Bilibili Gaming":     "BLG",
    "EDward Gaming":       "EDG",
    "Top Esports":         "TES",
    "Weibo Gaming":        "WBG",
    "LNG Esports":         "LNG",
    "Royal Never Give Up": "RNG",
    "Oh My God":           "OMG",
    "FunPlus Phoenix":     "FPX",
    "Invictus Gaming":     "IG",
}

_LOWER_ALIASES = {k.lower(): v for k, v in TEAM_ALIASES.items()}


def to_oe_name(name: str) -> str:
    """Return the Oracle's Elixir team_name for a team, or the input if no alias is known."""
    if not name:
        return name
    return _LOWER_ALIASES.get(name.lower(), name)
