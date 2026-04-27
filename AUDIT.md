# Points System Audit — LoL Fantasy LCK

**Status:** Exploratory. Mid-season, no code changes proposed for this season. Audit of current scoring fairness only.

**Snapshot used:** `audit_snapshot.db` (copy of `worktrees/mobile-ui-improvements/lol_fantasy.db`, 132 `game_results` rows spanning 2026-04-01 through 2026-04-15, 6 fantasy teams, 2 finalized weeks of matchups).

**Data caveat:** Several dates in this snapshot appear to be partial or synthetic seed data (e.g. 04-01 shows a 1-1 split that can't exist in BO3). The 04-15 Dplus KIA vs KT Rolster 2-1 series is clean real-shape data and is the primary concrete example below. Rerun `audit_queries.sql` against the Fly.io production DB (`/data/lol_fantasy.db`) for authoritative season-wide numbers.

---

## TL;DR

The scoring pipeline sums per-game fantasy points across every game a player appears in on a given date, with **no normalization for series length**. LCK regular season is BO3, so a series may be 2 games (2-0) or 3 games (2-1). Players in a 2-1 series accumulate **~50% more scoring opportunities** than identical-skill players in a 2-0 sweep — driven by the opponent's performance, not the roster's.

On the one clean 2-1 series in the snapshot (Dplus KIA vs KT Rolster, 2026-04-15), **Game 3 alone contributed 164 points of fantasy scoring** (152 player + 12 team-slot). Any fantasy team rostered with players from that series collected that entire tranche "for free" vs. a counterfactual 2-0 outcome. Concretely: **Blast Zone's Dplus KIA team slot scored 19 points on 04-15, of which 10 (52%) came from Game 3**.

Secondary findings:
- The **clean-sweep bonus is dead code** in BO3 format — it requires `total == 3 AND wins == 3`, an impossible outcome in BO3.
- The **perfect-game bonus** gives 3-game series one extra chance vs. 2-game series.
- `series_game_number` is already tracked in the database but never consulted by scoring logic — the normalization data is there, unused.
- **Per-game length variance** (Finding 8): inside a single game, raw counting stats (K/D/A/CS) accumulate roughly linearly with minutes played. A 25-min stomp and a 45-min slugfest can produce 1.5–2× swings in fantasy points for the same level of in-game performance. Unlike Finding 1, the data needed to fix this (`gamelength`) is **not** currently stored — it's in the OE CSV but `integrations/fetcher.py` drops it.

---

## 1. Scoring Formula Reference

### Per-player (`scoring.py:56-64`)
```python
pts = kills*3.0 + deaths*-1.0 + assists*1.5 + (cs/10)*0.5 + (2.0 if win else 0)
```
Weights customizable via `/admin/league-settings` (defaults in `database.py:690-704`).

### Per-team slot (`scoring.py:67-76`)
```python
pts = wins*5.0 + barons*1.0 + dragons*1.0
if clean_sweep:  pts += 3.0   # 3-0 sweep bonus
if perfect_game: pts += 5.0   # any game with 0 team deaths
```

### Aggregation (`scoring.py:162-210` → `matchups.py:75-96`)
1. For each date, load all `game_results` rows.
2. For each fantasy team's roster slot, sum points across **every game** the rostered player appeared in that day: `pts = sum(calc_player_points(...) for g in games)` (`scoring.py:201-207`).
3. Weekly matchup score = `SUM(fantasy_scores.points)` across all dates in the ISO week.

No normalization, no cap, no awareness of how many games the series had.

---

## 2. Findings

### Finding 1 — Unnormalized summing across BO3 games *(High)*

**Location:** `scoring.py:201-207`

```python
games = results_by_player.get(player_name, [])
pts = sum(
    calc_player_points(g["kills"], g["deaths"], g["assists"], g["cs"], g["win"])
    for g in games
)
```

**Mechanic:** Two LCK teams playing a BO3 on the same day both generate either 2 or 3 rows of `game_results` per player. A 2-1 series gives every player in it 50% more scoring surface than a 2-0 sweep. Identical per-game skill → different season totals based on opponent's resilience.

**Data (04-15, Dplus KIA vs KT Rolster, 2-1 series):**

| Game | series_game_number | Dplus KIA team-slot pts | KT Rolster team-slot pts |
|------|---|---|---|
| 1    | 1 | 8.0  (W + 1B + 2D) | 2.0  (L + 2D) |
| 2    | 2 | 1.0  (L + 1D)      | 10.0 (W + 2B + 3D) |
| 3    | 3 | **10.0 (W + 2B + 3D)** | **2.0 (L + 2D)** |
| **Total** | | **19.0** | **14.0** |

Game 3 is **53% of Blast Zone's 04-15 team-slot points** and **14% of Dragon Soul's**. If the series had ended 2-0 after Game 2, that scoring would not exist.

**Season-level exposure (from `audit_queries.sql` Q3):**

| series_game_number | player rows | total player pts | avg pts/row |
|---|---:|---:|---:|
| 1 | 60 | 865.8 | 14.43 |
| 2 | 40 | 544.0 | 13.60 |
| 3 | 10 | **152.0** | 15.20 |

| series_game_number | team rows | total team pts |
|---|---:|---:|
| 1 | 12 | 63.0 |
| 2 | 8  | 42.0 |
| 3 | 2  | **12.0** |

**164 total points (9.8% of all scoring in the snapshot) came from Game 3s** — points that only exist because *one* series failed to sweep. With the full season this proportion will compound.

---

### Finding 2 — `series_game_number` tracked but unused *(High, easy fix)*

**Location:** `database.py:57-73` (schema), `fetcher.py:164-171` (populator), `scoring.py` (never read).

`_series_game_num()` in `fetcher.py` already computes the 1/2/3 position of each game within a series and stores it on every `game_results` row. No code anywhere in `scoring.py` or `matchups.py` references this column. The normalization data exists, fully populated, unused.

Any mitigation strategy (weighting Game 3 differently, capping to best 2, PPG normalization) can key off this column without a schema change.

---

### Finding 3 — Clean-sweep bonus is dead code in BO3 *(Medium, cosmetic)*

**Location:** `scoring.py:81-100`

```python
return {t for t, s in stats.items() if s["total"] == 3 and s["wins"] == 3}
```

A BO3 series ends at 2 wins — no team can play 3 games **and** win all 3 in a BO3. The bonus fires only in BO5 (playoffs: 3-0 possible, 3-1, 3-2). **Q5 result against the snapshot: 0 rows**, as expected.

The `/admin/league-settings` panel and the CLAUDE.md documentation both mention this bonus as if it applies in regular season, which is misleading. Either:
- Remove from regular-season settings (leave for playoffs), or
- Redefine as "won all games in the series" (2-0 or 3-0), in which case it would also apply to every sweep.

---

### Finding 4 — Perfect-game bonus has more chances in longer series *(Medium)*

**Location:** `scoring.py:103-124`

```python
return {team for (team, _), deaths in game_deaths.items() if deaths == 0}
```

Checks per-`base_game_id`: each game with 0 total team deaths awards +5. A team in a 3-game series has 3 independent chances at this bonus; a 2-game sweep has 2. This is the same structural issue as Finding 1 applied to the bonus.

Mitigation: either awarded at most once per series, or scaled by games played.

---

### Finding 5 — Weekly rollup amplifies the daily issue *(High, consequence of #1)*

**Location:** `matchups.py:75-96`

```sql
SELECT fantasy_team_id, ROUND(COALESCE(SUM(points), 0), 2) AS total_points
FROM fantasy_scores
WHERE date BETWEEN ? AND ?
GROUP BY fantasy_team_id
```

Straight `SUM`. Whatever inflation the daily scoring produced is carried verbatim into the head-to-head matchup total, so this is where the BO3 luck becomes the decider of a W/L result.

---

### Finding 6 — Team-slot "wins × 5" baseline is OK, but stacks with other per-game terms *(Medium)*

**Location:** `scoring.py:148-153`

Wins are summed per date. A 2-0 sweep and a 2-1 winner both end the day with 2 wins, so the `wins*5` term is equal. **But** on the same day the 2-1 winner also accrues an extra game's worth of barons and dragons (`scoring.py:148-153`), and each team member accrues one more game of KDA/CS (Finding 1). The wins-themselves aren't the problem; the surrounding stat-count inflation is.

---

### Finding 7 — Mid-series substitution data gap *(Low, out of scope for a scoring fix)*

Oracle's Elixir only reports the players who actually played. If an LCK team rotates a substitute mid-series, the rostered fantasy player scores 0 for the games they didn't play, and the sub (who may not be rostered by anyone) scores nothing towards any fantasy team. This is an unavoidable data-source limitation, not a scoring-logic bug. Worth acknowledging but not fixable here.

---

### Finding 8 — Per-game length variance inflates counting stats *(High, conceptually distinct from Finding 1)*

**Location:** `scoring.py:56-64` (player formula), `integrations/fetcher.py:211-228` (ingestion drops `gamelength`), `database.py` `game_results` schema (no length column).

**Mechanic:** Traditional sports fantasy assumes fixed game length. LoL games don't — pro LCK games range roughly **22–50 minutes**, with a typical 2026 average around 30–32 min. Almost every counting stat the formula consumes scales with time-on-map:

| Stat | How it scales with game length |
|---|---|
| **CS** | Near-linear. A solo laner farms ~8–10 CS/min indefinitely; +20 minutes ≈ +180 CS ≈ **+9 fantasy points** at default 0.5/10. |
| **Kills / Assists** | Roughly linear. Long games produce more team fights and more total kills league-wide. |
| **Deaths** | Also linear (partial offset to kills/assists), but deaths are weighted lower (-1) than kills (+3) / assists (+1.5), so the offset is incomplete. |
| **Wins** | Length-independent (binary). |
| **Barons / Dragons** | Linear with length — long games allow multiple Baron spawns and full Dragon souls; short stomps may have 0–2 dragons total. |

**Worked illustrative comparison** (default weights, mid-laner with realistic lines):

| Scenario | K / D / A / CS | Player pts |
|---|---|---:|
| 25-min stomp win, dominant lane | 4 / 1 / 5 / 240 | `12 − 1 + 7.5 + 12 + 2 = 32.5` |
| 45-min slugfest win, average lane | 5 / 3 / 8 / 420 | `15 − 3 + 12 + 21 + 2 = 47` |

Same player, **arguably better game in scenario A**, scores **~31% fewer fantasy points** because the opponent surrendered before stats could accumulate. The gap widens for CS-heavy roles (top, ADC, mid) and narrows for supports (whose CS contribution is small). Junglers sit in between — their kill participation scales with length too.

**Compound effect with Finding 1:** A 2-1 series of long games is the worst-case for inflation. Three games × ~40 min vs. two games × ~28 min ≈ **120 vs 56 minutes of stat surface — over 2× variance from a single match-day**, none of it tied to roster-skill differences.

**Schema gap:** `gamelength` is provided as a top-level column in the Oracle's Elixir CSV (in seconds), but `integrations/fetcher.py` does not read it and `game_results` has no column for it. Any length-aware scoring requires (a) a tiny migration to add `gamelength` to `game_results`, (b) a one-line change in `fetcher.py` to populate it, and (c) backfill from a re-fetch of the season's CSV. OE also exposes pre-computed rate columns (`cspm`, `dpm`, `kp%`, `gpm`) which could be ingested instead of or alongside raw counts.

**Note:** The current scoring system does not just *fail to penalize* long games — it actively **rewards** the team that gets dragged into a slugfest, even when their opponent's stronger play simply got squandered by lategame variance. This is the inverse of how most traditional fantasy formats handle game-length variance (which is to say, they don't have to).

---

## 3. Data-Driven Impact

### Q1 — Series length distribution (snapshot)

| date       | team         | games | wins | shape |
|------------|--------------|------:|-----:|-------|
| 2026-04-01 | Gen.G vs T1  | 2 each | 1/1 | partial/seed (invalid BO3 outcome) |
| 2026-04-03 | Hanwha 2-0 Dplus KIA | 2 each | 2/0 | clean 2-0 sweep |
| 2026-04-07 | BRO vs KT    | 1 each | 1/0 | partial/seed |
| 2026-04-10 | T1 2-0 Hanwha | 2 each | 2/0 | clean 2-0 sweep |
| 2026-04-14 | Gen.G vs BRO | 1 each | 1/0 | partial/seed |
| 2026-04-15 | Dplus KIA 2-1 KT | 3 each | 2/1 | **clean 2-1 series** |

### Q2 — LCK games played by player (fairness variance)

| LCK Team | games/player |
|---|---:|
| Dplus KIA | 5 |
| Hanwha Life | 4 |
| KT Rolster | 4 |
| T1 | 4 |
| Gen.G | 3 |
| BRO | 2 |

Ratio max/min = **2.5×**. A fantasy owner who drafted Dplus KIA players has had 2.5× more scoring events than one who drafted BRO players, through no roster-skill decision of their own. (Partly data-partial; some of the variance is because not all teams have played the same number of series yet, but within a given series the 2-1 vs 2-0 difference is the same 50% swing.)

### Q3 — Game-3 scoring share

**164 points (9.8%)** of all player+team scoring in the snapshot came from Game 3 of the one 2-1 series. In a no-Game-3 counterfactual (series ended 2-0), those points would not exist.

### Q5 — Clean-sweep bonus fires

**0 rows.** Confirms Finding 3: dead code in regular season.

### Fantasy-team impact (directly drafted players)

In this snapshot no fantasy team drafted individual players from Dplus KIA or KT Rolster — all individual-player rosters are T1, Hanwha Life, or Gen.G. The BO3 2-1 effect therefore only landed on team-slot scoring:

- Blast Zone (Dplus KIA team slot): **+10 pts from Game 3** out of 19 total on 04-15
- Dragon Soul (KT Rolster team slot): +2 pts from Game 3 out of 14 total

Once a full season rolls in, the effect will fan out to individual-player slots as well.

---

## 4. Options for Post-Season Fix

Documented here so a later pass has somewhere to start. **Not implementing any of these now.**

**Group 1 — Series-length (Finding 1) options.** Address the BO3 2-0 vs 2-1 disparity.

| # | Approach | Change | Trade-off |
|---|---|---|---|
| A | **Points per game (PPG) normalization** | Divide total by games played, optionally × 2.5 to re-scale to "expected games". `scoring.py:201-207` becomes `pts = sum(...)/len(games) * EXPECTED_GAMES`. | Simple, one-file change. Penalizes performance in Game 3 even when you genuinely played well. |
| B | **Cap to best N games per series** | Count only best 2 performances per series. Requires grouping by `(date, team, opponent)` instead of flat date list. | More code change but rewards peak performance. Arbitrary choice of "best 2". |
| C | **Game-3-specific downweight** | Multiply Game 3 points by e.g. 0.5. Keyed off the already-populated `series_game_number`. | Preserves roster-skill rewards, trims the luck component. Feels ad hoc. |
| D | **Fix the clean-sweep bonus** | Either remove it from regular-season settings or redefine as "won all games in the series" (covers 2-0 sweeps in BO3). | Pure cleanup, doesn't address Finding 1 alone. |
| E | **Cap perfect-game bonus at once per series** | Track max 1 fire per `(team, date)` tuple. | Small fairness improvement. |

**Group 2 — Per-game length (Finding 8) options.** Address the stomp-vs-slugfest disparity inside a single game. All options in this group **require capturing `gamelength` from the OE CSV** (one-line fetcher change + `ALTER TABLE game_results ADD COLUMN gamelength_seconds INTEGER`).

| # | Approach | Change | Trade-off |
|---|---|---|---|
| F | **Per-minute stat normalization with reference length** | Multiply each counting stat by `REFERENCE_MIN / actual_min` before scoring. e.g. `kills_norm = kills * (32 / gamelength_min)`. Keep `wins`, `barons`, `dragons` unscaled (or scale only KDA+CS). | The most direct fix. Naturally rewards high-tempo dominance: 4 kills in 25 min beats 4 kills in 45 min. Risk: penalizes legitimate late-game carry performances; small-sample noise in very short games. |
| G | **Use OE's pre-computed rate columns** | Ingest `cspm`, `dpm`, `kp%` from the CSV and score on those (× reference time, or directly with re-tuned weights). | Cleanest data path — OE already does the per-minute math. Bigger schema and formula change; admin scoring panel needs new fields. |
| H | **Length-band multipliers** | Bin games into short / medium / long (e.g. <28 / 28-38 / >38 min) and apply 1.1× / 1.0× / 0.9× multipliers to counting stats. | Coarser than F but easier to explain to owners. Cliff effects at bin edges. |
| I | **Tilt weights toward win/objective bonuses** | Reduce KDA + CS weights, raise `win` and per-objective bonuses. Less length-sensitive because wins/objectives are nearer to fixed per game. | Indirect — softens the issue without solving it. Changes the character of the league (fewer carry-style heroics rewarded). |
| J | **Hybrid PPG-by-minute** | Combine A and F: divide total points by total minutes played that day, then × reference-day-minutes (e.g. 64 = 2 × 32). | One unified normalization for both findings. Strongest fix; most invasive code change. |
| K | **Cap stat values per game** | Hard cap CS (e.g. ≤ 10 × minutes), kills (e.g. ≤ 12), assists, etc. | Easy to implement. Crude — drops information for genuinely outlier-dominant games. |
| L | **Accept the variance** | Document that long games inflate, don't change scoring. Argue that variance evens out over a 10-week season. | Zero implementation cost. The objection: it doesn't even out for owners drafted to teams with consistent-style opponents (e.g. a team that always plays slugfests). |

**Recommended path (post-season, in priority order):**

1. **F + D + E** — capture `gamelength`, normalize counting stats by minute against a reference, fix the dead clean-sweep bonus, cap perfect-game per series. Smallest set of changes that addresses the largest fairness gap.
2. **A** — add PPG normalization for Finding 1 *if* simulation against the full season shows the BO3 effect remains material after F lands. (F alone already partially flattens 2-1 vs 2-0 because the inflated Game 3 minutes get normalized down.)
3. **J as the unified alternative** if (1) and (2) are landing together anyway — replaces both with a single conceptual rule.

B, C, G, H, I, K, L are documented for completeness; not recommended unless the simpler fixes prove insufficient or the league specifically wants their trade-off (e.g. C is appealing if Game 3 specifically — not length — is the perceived issue).

**Schema impact:**
- Group 1 options (A–E): no migration. `series_game_number` and `base_game_id` are already tracked.
- Group 2 options (F–K): require ingesting `gamelength` from the OE CSV. One `ALTER TABLE` + a one-liner in `integrations/fetcher.py` + a season backfill from re-fetching the CSV. G additionally needs `cspm`/`dpm`/`kp%` columns.

---

## 5. Reproduction / Verification

From the repo root (main checkout):

```bash
# Re-snapshot against whichever DB you want to audit
cp lol_fantasy.db worktrees/points-system-audit/audit_snapshot.db

cd worktrees/points-system-audit
sqlite3 audit_snapshot.db < audit_queries.sql
```

Every number in this document is traceable to a query in `audit_queries.sql`. Every code claim cites a `file:line` — spot-check by opening the file at that line.

For production-accurate numbers, snapshot the Fly.io volume's DB (`/data/lol_fantasy.db`) and rerun the same queries.
