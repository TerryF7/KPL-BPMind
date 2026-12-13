"""合成赛程，覆盖近期赛事选择、录像纠错和换边后的全局 BP。"""

import sqlite3
from contextlib import closing
from datetime import date

import pytest

from bpmind.draft.rules import TURNS
from bpmind.history.drafts import load_history


@pytest.fixture
def archive(tmp_path):
    path = tmp_path / "synthetic.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE games (game_id, match_id, game_number, league_id, league_name, series_start,
                                blue_team_id, red_team_id, is_peak_showdown, bp_coverage);
            CREATE TABLE bp_actions (game_id, action_id, source_order, camp, action, hero_id, hero_name,
                                     verified_order_from, verified_order_to);
            CREATE TABLE bp_precedence (game_id, earlier_action_id, later_action_id);
            CREATE TABLE lineups (game_id, camp, hero_id, hero_name);
        """)

        def read(*, before=date(2026, 10, 3), **kwargs):
            db.commit()
            return load_history(start=date(2026, 9, 1), before=before, database=path, **kwargs)

        yield db, read


def game(db, gid, *, match=None, number=1, teams=("A", "B"), league="20260003", day="2026-09-01",
         override=None):
    db.execute("INSERT INTO games VALUES (?, ?, ?, ?, '合成赛事', ?, ?, ?, 0, 'count_complete')",
               (gid, match or gid, number, league, day + " 15:00:00", *teams))
    for i, (camp, kind) in enumerate(TURNS, 1):
        hero = (override or {}).get(i, str(number * 100 + i))
        name = f"英雄{hero}"
        db.execute("INSERT INTO bp_actions VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL)",
                   (gid, f"api:{i}", i, camp, kind, hero, name))
        if kind == "pick":
            db.execute("INSERT INTO lineups VALUES (?, ?, ?, ?)", (gid, camp, hero, name))


def test_latest_event_does_not_fall_back_and_whitelist_limits_every_field(archive):
    db, read = archive
    game(db, "summer")
    game(db, "other", override={5: "900"})
    game(db, "missing", number=2)
    game(db, "peak", day="2026-10-02", league="20260004")
    db.execute("UPDATE games SET is_peak_showdown=1, bp_coverage='blind_pick' WHERE game_id='peak'")
    game(db, "cup", day="2026-10-02", league="20260002")
    latest = read()
    assert latest.league_id == "20260004" and not latest.drafts and latest.skipped == 0
    assert read(before=date(2026, 10, 2)).league_id == "20260003"
    assert read(league_id="20260003").skipped == 1
    assert read(league_id="20260002") is None
    assert read(match_ids=()) is None
    limited = read(match_ids=("summer",))
    assert [d.game_id for d in limited.drafts] == ["summer"]
    assert limited.skipped == 0 and "900" not in limited.names


def test_cross_team_inversion_needs_evidence_and_must_fit_verified_interval(archive):
    db, read = archive
    game(db, "flip")
    db.execute("UPDATE bp_actions SET source_order=11-source_order WHERE source_order IN (5,6)")
    assert read().skipped == 1
    db.execute("INSERT INTO bp_precedence VALUES ('flip', 'api:5', 'api:6')")
    assert read().drafts[0].heroes[4:7] == ("105", "106", "107")
    db.execute("UPDATE bp_actions SET verified_order_from=6, verified_order_to=7 WHERE action_id='api:5'")
    assert read().skipped == 1


def test_partial_game_preserves_team_usage_after_side_swap(archive):
    db, read = archive
    game(db, "first", match="M", override={5: "581"})
    db.execute("DELETE FROM bp_actions WHERE source_order=1")
    db.execute("UPDATE games SET bp_coverage='partial_reviewed'")
    game(db, "second", match="M", number=2, teams=("B", "A"), override={5: "582"})
    result = read()
    assert result.skipped == 1
    second, = result.drafts
    assert second.teams == ("B", "A") and second.day == date(2026, 9, 1)
    assert second.used[0] == {"106", "107", "110", "117", "120"}
    assert second.used[1] == {"108", "109", "118", "119", "581", "582", "583", "584", "585"}
    db.execute("DELETE FROM lineups WHERE game_id='first' AND hero_id='581'")
    assert read().skipped == 2


def test_skip_conflicting_actions_lineups_and_team_identities(archive):
    db, read = archive
    game(db, "first", match="M", override={5: "581"})
    game(db, "ban-used", match="M", number=2, teams=("B", "A"), override={1: "585"})
    game(db, "pick-used", match="M", number=3, override={5: "582"})
    game(db, "same-game", override={5: "581", 11: "585"})
    game(db, "wrong-team", teams=("A", None))
    game(db, "lineup")
    db.execute("UPDATE lineups SET hero_id='999' WHERE game_id='lineup' AND hero_id='105'")
    result = read()
    assert [d.game_id for d in result.drafts] == ["first"]
    assert result.skipped == 5
