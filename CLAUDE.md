# Working on Rifty

For everybody who changes this code, person or assistant. [README.md](README.md) says how to run it, where things are,
and how to deploy it. This file has the rules that the code relies on.

The owner writes Python and SQL a little past beginner level. So: plain code that can be read from top to bottom, raw
SQL, comments that say **why**, and no new dependency without asking.

## Before every commit

Run the whole test suite, in parts (see README). All of it has to pass. A mistake that you fix gets a test that failed
before the fix. Never make a test weaker so that it passes. There is no linter.

This repository is public: no passwords, no private details, no player photos, logos or champion art.

## The rules that matter

**One process.** The website, the draft clock (once a second) and the jobs (once a minute) run in one process, and
SQLite is one file. So `Procfile` says `--workers 1`, and it stays at that. Locks on small files next to the database
make sure that two processes do not do the same work, for example during a deploy.

**The clock.** Ask `clock.now_utc()` or `clock.today_utc()`, never `datetime.now()`, `date.today()` or SQL's `'now'`.
Tests replace the time there (fixture `set_clock`). Moments are stored as text in UTC, always `2027-05-14T17:40:00Z`,
so they can be compared with `<`. `helpers.utc_text()` writes them. A match belongs to the day it has in its
competition's own time zone.

**Jobs.** `services/jobs.py` works out what is due from the records in the database, not from the time of day. After a
break it catches up. Every step has to be safe to repeat: the second time there is nothing to do.

**Roster spots.** `roster_spots` says who held which player from which day to which day. Points of a day go to whoever
held the player on that day, so the past is never rewritten. Only `services/rosters.py` writes to that table, and a
test checks it. Use `rosters.change()`, with the day from `rosters.effective_day()`.

**The league door.** Every page of a league is under `/l/<number>/` and is made with `league_blueprint()` from
`blueprints/_league.py`. It checks that the person is in the league and fills in `g.league`, `g.team`, `g.member` and
`g.user`. To everybody else the league does not exist (404), the site admin included. Every form, and every page
outside a league, says who may use it with a decorator: `@member_required`, `@manager_required`,
`@commissioner_required`, `@login_required`, `@site_admin_required` or `@open_to_all`.

**The draft.** Messages from the draft room can come late, twice or in the wrong order. So each one says what its page
knew: the turn, how often the choice, the list or the draft had changed, and for a tap also its page and number.
`services/draft.py` refuses one that is out of date. Whatever a page has called "Saved" must hold until somebody
changes it. `tests/test_draft_orders.py` tries that with random messages. A new button in the room needs the same.

**One league at a time.** Every query on a league's table says `league_id = ?`. Work that is meant for all leagues
says so in the SQL: `-- all leagues`. A finished league is read only, and triggers in the database hold to that.

**`sqlite3.Row` has no `.get()`.** `row["name"]`, `row[0]`, `row.keys()`, `len(row)` and `dict(row)` work, nothing
else. For a column that may be missing write `dict(row).get("name")`.

**Reading and writing.** `from database import connection as db`, then `db.query`, `db.one` and `with
db.transaction():`. Two changes that belong together go into one transaction. SQL lives in `database/` or in an engine
in `services/`, never in a page. Plain `import database` is the door to the old 2026 database. Do not use it.

**Changing a table.** The site never changes tables by itself. `scripts/upgrade_database.py` does it, and `Procfile`
runs it before each start. It makes a backup first. For a change: write it into `database/schema.sql`, raise
`SCHEMA_VERSION` (also at the top of `schema.sql`), and add a step at the end of `STEPS` in `services/upgrades.py`. Keep
the old `schema.sql` next to `tests/data/schema_4.sql`, and `tests/test_upgrades.py` compares an upgraded database
with a new one. A step that has run on a real database is never changed again. Try it on a downloaded backup too.

**Crests.** `helpers.crest()` draws a team's crest on a page and `static/js/crest.js` draws it in the browser. Both have
to give the same, and a test compares them. A team's colour fills its bands and pages and belongs to one team in the
league. The colours inside its crest are free. An uploaded picture is stored in the database, and only what
`services/crest_pictures.py` has checked and stripped.

**Pages.** Every POST form has `{{ ui.csrf() }}` in it. The browser refuses scripts and styles written inside a page,
so they go into `static/`. A number that a style needs is passed with `data-vars="--x:3"`. Text from people is never
marked `|safe`.

**Words on the screen.** Short, plain British English. No jargon, no emojis, no long dashes, "they" for a person.
Roles are ADC and Team in the database and "Bot" and "Pro team" on the page (`helpers.role_name`).

## Adding a page

1. Put the function into the file of its subject in `blueprints/`. A new file also goes on the list `BLUEPRINTS` in `app.py`.
2. Write its template so that it works on a phone first (360 pixels wide), then on a wide screen.
3. Test it through the website, with the fixtures `app` or `season_app` and `website.sign_in()`.
4. `tests/website.py` opens every address by itself, as every kind of person. If yours has a new kind of number or name in it,
   add an example to `values_for()` there.

## Tests that watch over all this

| File | What it checks |
|---|---|
| `tests/test_guard.py` | Who may open and send what, leagues that stay apart, queries without a league, unsafe templates |
| `tests/test_links.py` | No link leads to a page that the person cannot open |
| `tests/test_arch.py` | Rosters, scores and schedules hold together, and the move from 2026 |
| `tests/test_isolation.py` | Tests never touch a real database or the internet |
| `tests/test_upgrades.py` | An upgraded database is the same as a new one |
| `tests/test_contract.py` | The functions that many files share keep their shape |
