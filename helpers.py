"""Small functions that many pages use. The ones in TEMPLATE_HELPERS can be called in every template."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import current_app, g, url_for
from markupsafe import Markup

import clock
import crests
from cards import card_look, champion_look, form_of, mood, moods_of, name_vars
from database import users
from pictures import art, champ_key, find_picture, looks, pic, popular, pro_colour, show_art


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


def player_url(item):
    """The page about ("player", 7) or ("team", 3), wherever their name stands. None if there is nobody."""
    if not item:
        return None
    if item[0] == "player":
        return url_for("players.show", player_id=item[1])
    return url_for("players.pro_team", pro_team_id=item[1])


def tabs():
    """The tab bar of the league we are in: [(key, label, address)]."""
    if g.league["status"] in ("setup", "drafting"):
        return _links(TABS, hidden=())
    return _links(TABS, hidden=("draft",))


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
# so on, the badges in static/img/icons.svg. The badge comes from the team's place in its league. So does the
# colour, unless its manager has chosen another one that was free. So two teams in one league never look the same.
# If somebody has built or uploaded a crest, the kit has it as a third part, see crests.py. The colour still fills the
# team's bands and pages. Always draw a crest with crest(), and take only kit[0] for a colour.

COLOURS = ["blue", "clay", "ochre", "green", "teal", "lilac", "violet", "slate"]
# --kg of each kit in static/css/ground.css: a phone colours the strip with its clock like the page below it
GROUNDS = {"blue": "#172e5b", "clay": "#472715", "ochre": "#3e2d08", "green": "#1b3729", "teal": "#02383a",
           "lilac": "#33294c", "violet": "#3c244b", "slate": "#27313e"}
BADGES = ["tally", "halves", "clock", "flame", "cross", "ring", "eye", "bolt", "bend", "up", "down", "rings", "waves", "three"]
SHIELD = "M6.5 3h27A3.5 3.5 0 0 1 37 6.5V23c0 9.2-6.4 15-17 19C9.4 38 3 32.2 3 23V6.5A3.5 3.5 0 0 1 6.5 3z"


def kit_at(place, colour=None, own_crest=None):
    """The kit of the team that joined at this place, counted from 0. colour and own_crest = what it has chosen, if
    anything."""
    usual = colour or COLOURS[place % len(COLOURS)], BADGES[(place + place // len(COLOURS)) % len(BADGES)]
    return (*usual, own_crest) if own_crest else usual


def kits_of(teams):
    """{team id: kit} for the teams of one league, as users.teams_in() gives them."""
    return {team["id"]: kit_at(place, team["colour"], crests.chosen_by(team)) for place, team in enumerate(teams)}


def next_colour(teams):
    """The colour for a new team: the one that goes with its place, or another if somebody has chosen that."""
    worn = {one[0] for one in kits_of(teams).values()}
    usual = COLOURS[len(teams) % len(COLOURS)]
    free = [colour for colour in COLOURS if colour not in worn]
    return usual if usual not in worn or not free else free[0]


def free_colours(teams, team_id):
    """What this team can choose from: its own colour, and those that nobody else wears."""
    worn = {one[0] for team, one in kits_of(teams).items() if team != team_id}
    mine = kits_of(teams)[team_id][0]
    return [colour for colour in COLOURS if colour == mine or colour not in worn]


def kit(team_id):
    """The kit of a team in the league we are in. A person without a team gets the first one."""
    if "kits" not in g:
        g.kits = kits_of(g.teams)
    return g.kits.get(team_id, kit_at(0))


def my_kit():
    """Inside a league your own team's colours, elsewhere the first."""
    if g.get("team"):
        return kit(g.team["id"])
    return kit_at(0)


def ground(team_kit):
    """The colour of the ground that the pages of this team stand on."""
    return GROUNDS[team_kit[0]]


def league_kit(league):
    """The kit of your team in a league that is not open: a row of users.leagues_of()."""
    own_crest = crests.chosen_by({"id": league["fantasy_team_id"], "league_id": league["id"],
                                  "crest_recipe": league["crest_recipe"], "crest_picture": league["crest_picture"]})
    return kit_at(league["team_place"], league["team_colour"], own_crest)


def crest(team_kit, size=28):
    """The crest of a fantasy team. This is the only function that draws one in a page, and Rifty.crest() in
    static/js/crest.js draws the same in the browser. No words for screen readers: the team's name stands beside it."""
    if len(team_kit) > 2:
        return crests.drawing(team_kit[2], size)
    colour, badge = team_kit
    icons = url_for("static", filename="img/icons.svg")
    return Markup('<svg class="crest kit-{}" width="{}" height="{}" viewBox="0 0 40 44" aria-hidden="true">'
                  '<path d="{}"/><use href="{}#badge-{}"/></svg>').format(
                      colour, size, round(size * 1.1), SHIELD, icons, badge)


def crest_colours():
    """The address of the small CSS file with the colours that crests can have."""
    return url_for("auth.crest_css", v=crests.COLOUR_MARK)


def icon(name, size=20):
    """One of the line icons in static/img/icons.svg."""
    icons = url_for("static", filename="img/icons.svg")
    return Markup('<svg class="i" width="{0}" height="{0}" viewBox="0 0 24 24" aria-hidden="true">'
                  '<use href="{1}#i-{2}"/></svg>').format(size, icons, name)


# ── Two sides of a matchup ───────────────────────────────────────────────────
# The line between two teams leans over whoever is behind. The numbers go into data-vars, the CSS does the rest.

def lean(ours, theirs):
    """How far the line leans, in per cent of the width: 1 for every 3 points, 15 at most. 0 = upright."""
    if ours is None or theirs is None:
        return 0
    return round(max(-15, min(15, (ours - theirs) / 3)), 2)


def push(gap):
    """How far the better one of a pair comes past the middle of the row: 1 per cent for every 5 points, 6 at most.
    Below 0 it is the right side that comes across."""
    return round(max(-6, min(6, (gap or 0) / 5)), 2)


def form_bars(last, average):
    """His last games as small bars, above the line if they were better than his average and below if not.
    `last` and `average` are what projections.details() gives."""
    if not last or not average or average <= 0:
        return ""
    bars = Markup("")
    for number, points in enumerate(last):
        better = points >= average
        height = max(1.5, min(10.5, abs(points / average - 1) * 16))
        bars += Markup('<path class="{}" d="M{} 11V{}"/>').format(
            "u" if better else "d", 4 + number * 8, round(11 - height if better else 11 + height, 1))
    said = f"Last {len(last)} games: {', '.join(pts(points) for points in last)}. Average {pts(average)}"
    return Markup('<svg class="tk" viewBox="0 0 {} 22" role="img" aria-label="{}"><path class="b" d="M0 11H{}"/>{}</svg>').format(
        len(last) * 8, said, len(last) * 8, bars)


# ── Numbers and words ────────────────────────────────────────────────────────

def pts(points):
    """81.25 -> "81.3". Always one figure after the point, and nothing at all if there is no number."""
    if points is None:
        return ""
    return f"{round(points, 1) + 0.0:.1f}".replace("-", "\u2212")    # + 0.0 turns "-0.0" into "0.0". \u2212 is a real minus


def signed(points):
    """12.34 -> "+12.3", for a difference."""
    if points is None:
        return ""
    return ("+" if round(points, 1) > 0 else "") + pts(points)


def whole_number(text):
    """What somebody wrote in an address or a form, as a number. None if it is none, or longer than SQLite can store."""
    text = text or ""
    return int(text) if len(text) <= 18 and text.isascii() and text.isdigit() else None


def ordinal(number):
    """3 -> "3rd"."""
    if number % 100 in (11, 12, 13):
        return f"{number}th"
    return f"{number}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(number % 10, 'th') }"


def role_name(role):
    """What people call the roles. In the database they are ADC and Team."""
    return {"ADC": "Bot", "Team": "Pro team"}.get(role, role)


# ── Times ────────────────────────────────────────────────────────────────────

def when(utc_text, zone=None):
    """2027-05-14T17:40:00Z -> "Fri 14 May, 18:40", in the time zone of the person who is looking, or in this one."""
    if not utc_text:
        return ""
    moment = datetime.strptime(utc_text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if zone is None:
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


TEMPLATE_HELPERS = [page_url, player_url, tabs, league_pages, my_leagues, unread, kit, kit_at, my_kit, league_kit, ground, crest,
                    crest_colours, icon, show_art, art, champ_key, find_picture, looks, pic, popular, pro_colour, lean, push, form_bars,
                    card_look, champion_look, form_of, mood, moods_of]
TEMPLATE_FILTERS = [when, day, pts, signed, ordinal, role_name, name_vars]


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
