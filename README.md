# Rifty

Fantasy leagues for pro League of Legends. Friends make a league, draft real pro players, and play each other every
week with the points those players score. Results come in by themselves.

It is a small website in Python: Flask for the pages, one SQLite file for the data, no other database and no
JavaScript framework. You can follow the code if you know a little Python and SQL.

- [Run it on your own computer](#run-it-on-your-own-computer)
- [Tests](#tests)
- [Where things are](#where-things-are)
- [Settings](#settings)
- [Put it on a server](#put-it-on-a-server)
- [Backups](#backups)
- [Bring the 2026 season across](#bring-the-2026-season-across)
- [Start a new season](#start-a-new-season)

The rules that the code relies on are in [CLAUDE.md](CLAUDE.md). Read them before you change something.

## Run it on your own computer

You need Python 3.11 or newer.

```bash
pip install -r requirements.txt
cp .env.example .env                       # then put a SECRET_KEY in it. The file says how to make one
python app.py                              # makes an empty database, rifty.db. Stop it again with Ctrl+C
python scripts/create_admin.py alex        # your account, as the person who runs the site
python app.py                              # http://localhost:5000
```

An empty site is not much to look at. This makes one with two seasons, eight teams and invented results:

```bash
python -m tests.season_2027 demo.db
DATABASE_PATH=demo.db DISABLE_SCHEDULER=1 python app.py
```

Sign in as `Alex`. The password is at the top of `tests/website.py`. `DISABLE_SCHEDULER=1` keeps the site from
fetching real results into the invented season. The invented season is in spring 2027, so away from those dates the
pages show it as not begun or as over.

To begin for real: sign in as the site admin, open `/site/`, add a competition and say where its results come from.
After that anybody with an account can make a league with it at `/leagues/new` and send out an invite link. Nobody can
make an account without such a link.

## Tests

```bash
python -m pytest tests/test_moves.py       # one file, while you work on something
```

There are more than 2,000 tests, so run them all in parts side by side. This takes about six minutes on four
processors:

```bash
ls tests/test_*.py         | xargs -n 8 -P 4 python -m pytest -q
ls tests/browser/test_*.py | xargs -n 1 -P 2 python -m pytest -q
```

Everything passed if no line says `failed` or `error`.

Tests use databases in temporary folders and never the internet. Those in `tests/browser/` click through the site in
a real browser. They need Node with Playwright (`npm install -g playwright`, then `npx playwright install chromium`)
and are skipped without it.

## Where things are

A click goes through three layers. A page function in `blueprints/` reads the form and picks the template. The rules
of the game are in `services/`. The SQL is in `database/`.

| Place | What is in it |
|---|---|
| `app.py` | Puts the website together: checks at the start, protection, pages, error pages |
| `scheduler.py` | Calls `services/jobs.py` once a minute |
| `clock.py` | The only place that asks what time it is |
| `helpers.py` | Small functions that many pages use |
| `cards.py`, `pictures.py` | The player cards, and where their pictures come from |
| `crests.py` | Draws the teams' crests. The pieces are in `static/img/crests.svg` and `data/crests.json` |
| `blueprints/` | The pages, one file per subject. `_league.py` is the door to a league |
| `services/` | The rules: `draft`, `moves`, `trades`, `scoring`, `weeks`, `matchups`, `rosters`, `rules`, `leagues` and more |
| `services/jobs.py` | What happens without a click: results, points, closing weeks, claims, trades, backups |
| `database/schema.sql` | Every table, with what its columns mean. The best place to start |
| `database/connection.py` | How to read and write: `db.query`, `db.one`, `db.transaction` |
| `integrations/` | Leaguepedia (results), lolesports.com (dates), and files in Oracle's Elixir's format by hand |
| `templates/`, `static/` | HTML, and CSS, JavaScript, fonts and icons. Nothing has to be built |
| `data/` | Small fixed facts: team colours, short names, the colours that go with each champion, and what a crest can be built from |
| `scripts/` | Things you start by hand. Each file says at the top what it does |

Every file begins with a few lines about what it is for.

Some files are left over from the 2026 app, and only old tests use them. Do not build on them:

- `services/legacy_*.py`, `services/waivers.py`, `services/queued_moves.py`, `services/debrief.py`, `services/recap.py`
- `integrations/fetcher.py`, `integrations/lolesports_schedule.py`, `integrations/notifications.py`,
  `integrations/team_aliases.py`
- `database/__init__.py` and the modules that it names

## Settings

They come from environment variables. On your own computer they are read from `.env`.

| Name | What it does |
|---|---|
| `SECRET_KEY` | Signs the login cookies. Needed, at least 32 characters |
| `DATABASE_PATH` | The database file. Needed |
| `CREATE_EMPTY_DATABASE` | `1` = make an empty database if there is none |
| `ART_FOLDER` | Folder with champion art, player photos and team logos. Empty = the site works without pictures |
| `GMAIL_USER`, `GMAIL_PASSWORD` | A Gmail account and its app password, to send messages by email as well |
| `DISABLE_SCHEDULER` | `1` = no background jobs. For moving a database, not for every day |
| `LOLESPORTS_API_KEY` | Only if lolesports.com ever changes the public key that is in the code |

The points, the roster, when rosters lock and so on are not here. Each league sets them for itself.

**Pictures** are not in this repository, because they belong to others. With `ART_FOLDER` set,
`python scripts/fetch_champions.py` gets the champion art from Riot. Player photos and team logos come from a zip file,
with `python scripts/import_pictures.py pictures.zip` or on the page `/site/pictures`. The top of
`services/picture_files.py` says how the files have to be called.

## Put it on a server

The site runs on Railway as one service with one volume. Another host works too if it has a disk that stays and lets
one process run all the time.

1. Make a service from this repository. `Procfile` tells it how to start. If the service has a start command of its own
   in its settings, take it out, because it would win over `Procfile`.
2. Add a volume to it and mount it at `/data`. **Everything else on the disk is gone after each deploy.**
3. Set these variables:

   ```
   SECRET_KEY=            a new one, not the one from your computer
   DATABASE_PATH=/data/rifty.db
   ART_FOLDER=/data/art
   CREATE_EMPTY_DATABASE=1
   ```

4. Deploy. In the service's own shell, so that it works on the volume:

   ```bash
   python scripts/create_admin.py alex
   python scripts/fetch_champions.py
   ```

5. Take `CREATE_EMPTY_DATABASE` away again. If the volume is ever missing, the site then stops with a clear message
   instead of starting empty.
6. Set the health check to `/healthz`. It answers 200 if the database, the jobs and the draft clock work, and 503
   if not. The site admin finds the reason at `/site/jobs`.

Keep it at **one instance and one worker**, as in `Procfile`. The draft clock and the jobs run inside the website, and
SQLite is one file on one disk. Leave Railway's sleeping mode ("Serverless") off, or nothing happens while nobody looks.

### When the tables change

The website never changes the tables of a database. A script does it, and `Procfile` runs it before each start:

```bash
python scripts/upgrade_database.py
```

If the database is up to date, nothing happens. If it is from an earlier version, the script makes a backup and checks
it, then brings the database up to the version in `database/connection.py`. Either everything happens or nothing. If it
can't be done, it says why and the website does not start. So after a deploy with new tables there is nothing to do.
On your own computer you start it by hand when the website says that the database has an earlier version.

There is no way back to an earlier version. If you have to go back to older code, restore the backup that the script
has made.

## Backups

Every night at 03:00 UTC the whole database is copied to the folder `backups` next to it, and the copy is checked. The
last 14 nights are kept. `/site/backups` shows them, makes one at once, and lets you download one.

They lie on the same volume as the database. That helps after a mistake, not if the volume is lost. **Download one now
and then**, and switch on the host's own volume backups too. A backup has people's names, email addresses and password
hashes in it, so keep it to yourself.

To put one back, in the service's own shell:

```bash
python scripts/restore_backup.py /data/backups/rifty-20270514-030000.db
```

It checks the backup, saves what is there now, and only then replaces it. A backup from before a change of the tables is
brought up to date on the way. It also takes a downloaded zip that you have copied to the volume. The site can stay up,
and the jobs fetch what has happened since. The pictures in `ART_FOLDER` are not in a backup: the scripts above get them
again. Crests that managers have uploaded are in it.

## Bring the 2026 season across

The 2026 app had one league in another kind of database. A script copies it into a new file as league 1, finished and
read only. Accounts and passwords come along. Do this on your own computer, on a downloaded copy.

1. Get a copy of the old database, `lol_fantasy.db`, and of `draft_state.json`.
2. Run the script with the name of the team that won:

   ```bash
   python scripts/migrate_2026.py lol_fantasy.db new.db --draft draft_state.json --champion "Team name"
   ```

   It never writes to the old file. It compares old and new, and if anything differs there is no `new.db`. Read the
   lines that begin with "Look at".
3. Look at it: `DATABASE_PATH=new.db DISABLE_SCHEDULER=1 python app.py`
4. Copy `new.db` to the server's volume, start the site there with an empty database as above, and put the file in its
   place in the service's own shell:

   ```bash
   python scripts/restore_backup.py /data/new.db
   ```

Old links and bookmarks keep working: `blueprints/redirects.py` leads them to the new pages.

## Start a new season

1. The site admin adds the new competition at `/site/competitions` and says where its results come from. "Fetch the
   results now" then gets its teams, players and matches.
2. The person who runs the league goes to League, Manage and "Close league", and says who won. The season stays there
   for everyone to read.
3. In the same place they press "Start next season" and choose the competition and the time of the draft. The people,
   team names, crests and rules come along.
4. Manage in the new league lists what is still to do before the draft.

The season of 2026 was closed when it came across, so for that league it begins with step 1 and goes on with step 3.
