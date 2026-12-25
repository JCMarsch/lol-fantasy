"""Small functions that many pages use. The ones in TEMPLATE_HELPERS can be called in every template."""

import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import current_app, g, url_for
from markupsafe import Markup

import clock
from database import site, users


# ── Addresses and tabs ───────────────────────────────────────────────────────
# Pages arrive one package at a time. A tab whose page does not exist yet is left out.
# The names on the right are the agreed endpoint names: blueprint.function.

TABS = [("draft", "Draft", "draft.room"),            # only until the draft is over
        ("week", "This week", "week.index"),
        ("team", "My team", "team.index"),
        ("players", "Players", "players.index"),
        ("league", "League", "table.index")]

LEAGUE_PAGES = [("table", "Table", "table.index"),
                ("fixtures", "Fixtures", "table.fixtures"),
                ("matches", "Pro matches", "matches.index"),
                ("rules", "Rules", "manage.read_rules"),
                ("history", "History", "manage.history"),
                ("manage", "Admin", "manage.index")]      # only for the commissioner


def page_url(endpoint, **values):
    """The address of a page, or None if that page has not been built yet."""
    if endpoint not in current_app.view_functions:
        return None
    return url_for(endpoint, **values)


def tabs():
    """The tab bar of the league we are in: [(key, label, address)]."""
    before_the_season = g.league["status"] in ("setup", "drafting")
    return _links(TABS, hidden=() if before_the_season else ("draft",))


def league_pages():
    """The second row, under the League tab."""
    return _links(LEAGUE_PAGES, hidden=() if g.member["role"] == "commissioner" else ("manage",))


def _links(pages, hidden):
    links = [(key, label, page_url(endpoint)) for key, label, endpoint in pages if key not in hidden]
    return [link for link in links if link[2]]


# ── What the header needs ────────────────────────────────────────────────────

def my_leagues():
    """Every league of the person who is signed in. Asked once per request."""
    if "my_leagues" not in g:
        g.my_leagues = users.leagues_of(g.user["id"])
    return g.my_leagues


def unread():
    return users.unread_count(g.user["id"])


# ── A fantasy team's colour and badge ────────────────────────────────────────
# A kit is (colour, badge), for example ("blue", "tally"). The colours are in base.css as .kit-blue and
# so on, the badges in static/img/icons.svg. They come from the team's place in its league, so two teams
# in one league never look the same.

COLOURS = ["blue", "clay", "ochre", "green", "teal", "lilac", "violet", "slate"]
BADGES = ["tally", "halves", "clock", "flame", "cross", "ring", "eye", "bolt", "bend", "up", "down", "rings", "waves", "three"]
SHIELD = "M6.5 3h27A3.5 3.5 0 0 1 37 6.5V23c0 9.2-6.4 15-17 19C9.4 38 3 32.2 3 23V6.5A3.5 3.5 0 0 1 6.5 3z"


def kit_at(place):
    """The kit of the team that joined at this place, counted from 0."""
    return COLOURS[place % len(COLOURS)], BADGES[(place + place // len(COLOURS)) % len(BADGES)]


def kit(team_id):
    """The kit of a team in the league we are in. A person without a team gets the first one."""
    if "kits" not in g:
        g.kits = {team["id"]: kit_at(place) for place, team in enumerate(g.teams)}
    return g.kits.get(team_id, kit_at(0))


def my_kit():
    """Inside a league your own team's colours, elsewhere the first."""
    if g.get("team"):
        return kit(g.team["id"])
    return kit_at(0)


def crest(team_kit, size=28):
    """The shield of a fantasy team."""
    colour, badge = team_kit
    icons = url_for("static", filename="img/icons.svg")
    return Markup('<svg class="crest kit-{}" width="{}" height="{}" viewBox="0 0 40 44" aria-hidden="true">'
                  '<path d="{}"/><use href="{}#badge-{}"/></svg>').format(
                      colour, size, round(size * 1.1), SHIELD, icons, badge)


def icon(name, size=20):
    """One of the line icons in static/img/icons.svg."""
    icons = url_for("static", filename="img/icons.svg")
    return Markup('<svg class="i" width="{0}" height="{0}" viewBox="0 0 24 24" aria-hidden="true">'
                  '<use href="{1}#i-{2}"/></svg>').format(size, icons, name)


# ── Pictures ─────────────────────────────────────────────────────────────────
# Champion art, player photos and team logos are not in the repository. They are shown only when the site
# setting show_art is "1" and the file is there. Otherwise every page gets a plain field of colour, so a
# page has to look right without them.

ART_FOLDERS = ("champions", "players", "teams")


def art_folder():
    """Where the pictures are, or "" if there are none. It lies outside the repository, on the volume."""
    return os.environ.get("ART_FOLDER", "")


def show_art():
    if "show_art" not in g:
        g.show_art = bool(art_folder()) and site.setting("show_art", "0") == "1"
    return g.show_art


def art(kind, name, x=50, y=30):
    """A picture that fills the box around it, or a plain field of colour if there is none.

    kind is one of ART_FOLDERS. name is the file name without .webp, for a champion his Data Dragon
    name (champ_key). x and y say where the face is, in per cent of the picture.
    """
    if kind not in ART_FOLDERS:
        raise ValueError(f"Unknown kind of picture: {kind}")
    file_name = f"{name}.webp"
    if not show_art() or not os.path.isfile(os.path.join(art_folder(), kind, file_name)):
        return Markup('<span class="art plain" aria-hidden="true"></span>')
    return Markup('<span class="art" data-vars="--fx:{};--fy:{}" aria-hidden="true"><img src="{}" alt=""></span>').format(
        x, y, url_for("auth.art_file", kind=kind, file_name=file_name))


# ── Times ────────────────────────────────────────────────────────────────────

def when(utc_text):
    """2027-05-14T17:40:00Z -> "Fri 14 May, 18:40", in the time zone of the person who is looking."""
    if not utc_text:
        return ""
    moment = datetime.strptime(utc_text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    zone = g.user["time_zone"] if g.get("user") else "Europe/London"
    local = moment.astimezone(ZoneInfo(zone))
    return f"{local:%a} {local.day} {local:%b, %H:%M}"


def day(iso_day):
    """2027-05-14 -> "Fri 14 May". For match days, which are the same day for everybody."""
    if not iso_day:
        return ""
    date = datetime.strptime(iso_day, "%Y-%m-%d")
    return f"{date:%a} {date.day} {date:%b}"


def utc_text(moment):
    """The one shape in which moments are stored: 2027-05-14T17:40:00Z."""
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_CHAMP_ALIASES = {
    "Nunu & Willump":  "Nunu",
    "Nunu&Willump":    "Nunu",
    "Wukong":          "MonkeyKing",
    "Renata Glasc":    "Renata",
    "RenataGlasc":     "Renata",
    "Fiddlesticks":    "FiddleSticks",
}


def champ_key(name):
    """A champion's name as Data Dragon writes it in file names."""
    if not name:
        return ""
    if name in _CHAMP_ALIASES:
        return _CHAMP_ALIASES[name]
    key = name.replace("'", "").replace(" ", "").replace(".", "").replace("&", "")
    return _CHAMP_ALIASES.get(key, key)


TEMPLATE_HELPERS = [page_url, tabs, league_pages, my_leagues, unread, kit, kit_at, my_kit, crest, icon, show_art,
                    art, champ_key]
TEMPLATE_FILTERS = [when, day]


# ── From the 2026 app ────────────────────────────────────────────────────────
# Used only by tests. The lock is now weeks.state(), the week a row
# in fantasy_weeks and the slot order part of the league's rules. Delete these with services/waivers.py.

SLOTS = ["Top", "Jungle", "Mid", "ADC", "Support", "Flex", "Team"]
_SLOT_RANK = {s: i for i, s in enumerate(SLOTS)}


def _sort_roster(rows):
    return sorted(rows, key=lambda r: _SLOT_RANK.get(r["slot"], 99))


def _week_range():
    today = clock.today_utc()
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
        now = clock.now_utc()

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
