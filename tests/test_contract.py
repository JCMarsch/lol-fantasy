"""The functions that several packages share. If this test fails, a signature has changed and every
file that calls it has to change too. (Section 14 of the plan. The draft functions come with it.)"""

import importlib
import inspect

import pytest

CONTRACT = """
database.connection.query(sql, args=())
database.connection.one(sql, args=())
database.connection.transaction()
database.connection.reading()
database.connection.create(path)
database.connection.check_at_start()
database.connection.backup_to(path)
services.rosters.fit(slots, items)
services.rosters.change(league_id, slots, changes, effective, how)
services.rosters.correct(league_id, slots, changes, user_id, why, now)
services.rosters.finish_draft(league_id, draft_id, slots, now)
services.rosters.effective_day(league_id, now)
services.rosters.on_day(league_id, day)
services.scoring.score_day(league_id, day)
services.scoring.queue_day(competition_id, day, now)
services.scoring.score_waiting_days()
services.rules.make(preset='Usual', limits=True, **changes)
services.rules.check(rules, teams=None, limits=True)
services.rules.for_day(league_id, day)
services.rules.change(league_id, user_id, new_rules, today, now)
services.rules.visible(rules)
services.rules.shapes_that_fit(pool, teams)
services.weeks.refresh(league_id, now)
services.weeks.add(league_id, label, starts_on, ends_on, now)
services.weeks.set_locks(league_id, now, squeeze=False)
services.weeks.state(week, now, today, first_start=None)
services.weeks.missing(league_id, week_no)
services.weeks.close(league_id, week_no, now, user_id=None)
services.weeks.close_due(league_id, now)
services.matchups.standings(league_id)
services.matchups.write_results(league_id, day)
services.matchups.draw(league_id)
services.moves.request(league_id, team_id, add, drop, user_id, now)
services.moves.run_queued(league_id, now)
services.moves.run_claims(league_id, now)
services.trades.complete_due(league_id, now)
services.trades.force(league_id, trade_id, user_id, why, now)
services.leagues.start_season(league_id, user_id)
services.leagues.add_test_weeks(league_id, user_id, now)
services.projections.for_items(league_id, items, day)
services.notify.send(user_ids, league_id, kind, text, url)
services.ingest.run(competition_id, source)
services.backups.make()
""".split("\n")[1:-1]


@pytest.mark.parametrize("line", CONTRACT)
def test_signature(line):
    path, arguments = line.split("(", 1)
    module, name = path.rsplit(".", 1)
    function = getattr(importlib.import_module(module), name)
    assert str(inspect.signature(function)) == "(" + arguments
