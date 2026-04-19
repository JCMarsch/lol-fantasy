# LoL Fantasy — LCK Draft League

A private fantasy league app for drafting LCK pro players and earning points based on real game performance. Built with Flask + SQLite, auto-updates daily from Oracle's Elixir data.

---

## File Structure

```
├── app.py              # Flask routes and app entry point
├── auth.py             # Login/admin/team-owner decorators
├── database.py         # All DB helpers (raw sqlite3, no ORM)
├── draft.py            # Snake draft logic and state management
├── fetcher.py          # Downloads OE CSV, ingests game results
├── scheduler.py        # APScheduler daily job at 23:00 UTC
├── scoring.py          # Fantasy point calculation logic
├── requirements.txt
├── templates/
│   ├── base.html
│   ├── login.html
│   ├── standings.html
│   ├── players.html
│   ├── player_detail.html
│   ├── team_detail.html
│   ├── scores.html
│   ├── draft.html
│   ├── draft_setup.html
│   └── admin.html
└── lol_fantasy.db      # Created automatically on first run
```

---

## Scoring System

**Players** (Top/Jungle/Mid/ADC/Support/Flex slots):
- Kill: +3 pts
- Death: −1 pt
- Assist: +1.5 pts
- CS per 10 minutes: +0.5 pts
- Win bonus: +2 pts

**Team slot** (pro team name):
- Win: +5 pts
- Baron: +1 pt
- Dragon: +1 pt
- Clean sweep (3–0 on the day): +3 pts
- Perfect game (0 team deaths): +5 pts

---

## Local Setup

**Requirements:** Python 3.10+ (tested on 3.14)

```bash
pip install -r requirements.txt
python app.py
```

Visit `http://localhost:5000`. On first run the DB is created automatically.

### Running tests

```bash
pytest
```

Tests cover pure logic (scoring, draft snake order, matchup scheduling, fetcher helpers, roster lock window, champion name normalisation). They don't require the DB or a running server.

**First-run steps:**

1. Run the fetcher once to populate players and game results:
   ```bash
   python fetcher.py
   ```
2. Create an admin account directly in the DB (or add a one-time seed):
   ```python
   import database as db
   from werkzeug.security import generate_password_hash
   db.init_db()
   db.create_user("admin", generate_password_hash("yourpassword"), is_admin=True, fantasy_team_id=None)
   ```
3. Log in at `/login`, go to Admin, create fantasy teams and user accounts for each player.
4. Go to `/draft/setup`, assign teams, and start the draft.

---

## PythonAnywhere Deployment

### 1. Upload files

Option A — via the Files tab: upload all `.py` files, `requirements.txt`, and the `templates/` folder.

Option B — via a public git repo:
```bash
git clone https://github.com/you/lol-fantasy.git
```

### 2. Create a virtualenv

In a PythonAnywhere Bash console:
```bash
mkvirtualenv lolfantasy --python=python3.12
pip install -r /home/yourusername/lol-fantasy/requirements.txt
```

### 3. Configure the WSGI file

In the **Web** tab, click your app's WSGI configuration file link and replace its contents with:

```python
import sys
import os

path = '/home/yourusername/lol-fantasy'
if path not in sys.path:
    sys.path.insert(0, path)

os.environ['SECRET_KEY'] = 'your-secret-key-here'

from app import app as application
```

### 4. Set environment variables

In the **Web** tab → *Environment variables* section (or in the WSGI file as shown above):
- `SECRET_KEY` — a long random string (e.g. `python -c "import secrets; print(secrets.token_hex(32))"`)

### 5. Scheduled daily fetch

PythonAnywhere's free tier doesn't support APScheduler reliably on always-on tasks. Instead, disable the scheduler import (or it will fail on free tier) and set up a **Scheduled Task** in the *Tasks* tab:

- Command: `python /home/yourusername/lol-fantasy/fetcher.py`
- Time: `23:00 UTC` daily

To disable the in-process scheduler when running on PythonAnywhere, set an environment variable:
```
DISABLE_SCHEDULER=1
```
Then in `scheduler.py`, wrap `start_scheduler()` with:
```python
if not os.environ.get("DISABLE_SCHEDULER"):
    scheduler.start()
```

### 6. Reload the app

Click **Reload** in the Web tab. Visit `yourusername.pythonanywhere.com`.

---

## Draft Rules

- 6 teams, 7 slots each: Top, Jungle, Mid, ADC, Support, Flex, Team
- 42 total picks in snake order (round 1: teams 1→6, round 2: teams 6→1, etc.)
- Flex slot accepts any player role
- Team slot picks a pro team name (earns team-level bonus points)
- Only the team on the clock can submit a pick (or admin)
