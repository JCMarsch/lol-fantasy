"""Pure helpers shared across routes. No side effects on import — safe to unit-test."""

from datetime import date, datetime, timedelta, timezone


SLOTS = ["Top", "Jungle", "Mid", "ADC", "Support", "Flex", "Team"]
_SLOT_RANK = {s: i for i, s in enumerate(SLOTS)}


_CHAMP_ALIASES: dict = {
    "Nunu & Willump":  "Nunu",
    "Nunu&Willump":    "Nunu",
    "Wukong":          "MonkeyKing",
    "Renata Glasc":    "Renata",
    "RenataGlasc":     "Renata",
    "Fiddlesticks":    "FiddleSticks",
}


def _sort_roster(rows):
    return sorted(rows, key=lambda r: _SLOT_RANK.get(r["slot"], 99))


def _champ_key(name: str) -> str:
    if not name:
        return ""
    if name in _CHAMP_ALIASES:
        return _CHAMP_ALIASES[name]
    key = name.replace("'", "").replace(" ", "").replace(".", "").replace("&", "")
    return _CHAMP_ALIASES.get(key, key)


def _week_range():
    today = date.today()
    start = today - timedelta(days=today.weekday())
    end   = start + timedelta(days=6)
    return str(start), str(end)


def is_roster_locked(settings=None, now=None):
    """
    True during the lock window: Tue 22:00 UTC → Sun 22:00 UTC.
    Moves submitted during this window are queued and executed at unlock
    (Sun 22:00 UTC) so they land in waiver_claims before the next midnight
    waiver pass.

    Callers in app code pass nothing; settings are fetched from the DB and
    `now` defaults to the current UTC time. Tests pass both in directly.
    """
    if settings is None:
        import database as db
        settings = db.get_league_settings()
    if now is None:
        now = datetime.now(timezone.utc)

    lock_day    = int(settings.get("lock_day", 1))
    lock_hour   = int(settings.get("lock_hour_utc", 22))
    unlock_hour = int(settings.get("unlock_hour_utc", 22))
    unlock_day  = 6

    dow, hour = now.weekday(), now.hour
    if dow == lock_day and hour >= lock_hour:
        return True
    if lock_day < dow < unlock_day:
        return True
    if dow == unlock_day and hour < unlock_hour:
        return True
    return False
