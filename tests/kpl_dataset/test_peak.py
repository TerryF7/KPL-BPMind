"""合成的小局和规则文本，仅用于验证巅峰对决标注。"""

import sqlite3
from contextlib import closing

import pytest

from data.kpl_dataset.sources.matches import _SCHEMA
from data.kpl_dataset.snapshot.peak import build


def sample(db, *, rules="", bo=7, game=7, overlap=0, picks=0, bans=0, issue=None):
    db.executescript(_SCHEMA)
    db.execute("CREATE TABLE announcements(announcement_id TEXT, body TEXT, source_url TEXT)")
    db.execute("INSERT INTO announcements VALUES ('637635', ?, 'test:rule')", (rules,))
    db.execute("""INSERT INTO leagues(league_id,league_name,schedule_status,source_url,schedule_url,
                      source_sha256,in_latest_index) VALUES ('20240004','合成赛','available','l','s','sha',1)""")
    db.execute("""INSERT INTO matches(match_id,league_id,bo,status,team1_score,team2_score,
                      source_url,source_sha256,in_latest_schedule) VALUES ('M','20240004',?,2,?,?,'s','sha',1)""",
               (bo, bo // 2 + 1, bo // 2))
    db.execute("""INSERT INTO games(game_id,match_id,game_number,bp_status,order_status,ban_count,
                      pick_count,source_url,in_latest_schedule,bp_source_status)
               VALUES ('G','M',?,?,?,?,?,'test:game',1,?)""",
               (game, "partial" if picks or bans else "missing", "source_array" if picks or bans else "not_observed",
                bans, picks, "array" if picks or bans else "empty_array"))
    for i in range(10):
        db.execute("INSERT INTO lineups(game_id,source_order,camp,hero_id) VALUES ('G',?,?,?)",
                   (i + 1, 1 if i < 5 else 2, str(i if i < 5 else i - overlap)))
    for i in range(picks + bans):
        db.execute("INSERT INTO bp_actions(game_id,source_order,action) VALUES ('G',?,?)",
                   (i + 1, "pick" if i < picks else "ban"))
    if issue:
        db.execute("INSERT INTO match_data_issues(issue,match_id,source_url) VALUES (?,'M','s')", (issue,))


@pytest.mark.parametrize(("fixture", "basis", "shared", "rule_url"), [
    ({"rules": "第7局巅峰对决"}, "event_rule", 0, "test:rule"),
    ({"rules": "第9局巅峰对决", "bo": 9, "game": 9}, "event_rule", 0, "test:rule"),
    ({"overlap": 5, "picks": 5}, "mirrored_decider_lineups", 5, "test:game"),
    ({"overlap": 1}, "mirrored_decider_lineups", 1, "test:game"),
])
def test_peak_keeps_interface_actions_separate_from_final_lineups(fixture, basis, shared, rule_url):
    with closing(sqlite3.connect(":memory:")) as db:
        sample(db, **fixture)
        build(db)
        assert db.execute("SELECT is_peak_showdown,bp_status,order_status FROM games").fetchone() == (
            1, "blind_pick", "not_applicable")
        assert db.execute("""SELECT peak_basis,peak_evidence_url,shared_heroes,blue_lineup_heroes,red_lineup_heroes,
                             source_picks,source_bans FROM peak_showdowns""").fetchone() == (
            basis, rule_url, shared, 5, 5, fixture.get("picks", 0), 0)
        assert db.execute("SELECT count(*) FROM bp_actions").fetchone() == (fixture.get("picks", 0),)


@pytest.mark.parametrize(("fixture", "basis"), [
    ({}, "unverified_decider"),
    ({"bo": 5, "game": 3, "picks": 10}, "insufficient_evidence"),
    ({"bo": 9, "game": 7, "rules": "第7局巅峰对决。第9局巅峰对决", "bans": 10}, "observed_ban"),
    ({"rules": "第7局巅峰对决", "bans": 1}, "conflicting_evidence"),
    ({"rules": "第7局巅峰对决", "issue": "duplicate_game_number"}, "conflicting_evidence"),
])
def test_other_or_unverified_games_are_excluded(fixture, basis):
    with closing(sqlite3.connect(":memory:")) as db:
        sample(db, **fixture)
        build(db)
        expected = 0 if basis == "observed_ban" else None
        assert db.execute("SELECT is_peak_showdown,peak_basis FROM games").fetchone() == (expected, basis)
        assert db.execute("SELECT count(*) FROM peak_showdowns").fetchone() == (0,)
