"""合成赛程，覆盖近期赛事选择、核验轮次和换边后的全局 BP。"""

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
            CREATE TABLE leagues (league_id PRIMARY KEY, league_name);
            CREATE TABLE matches (match_id PRIMARY KEY, match_key AS ('api:' || match_id), league_id, start_time, end_time);
            CREATE TABLE games (game_id, match_id, game_number, blue_team_id, red_team_id, order_status, bp_status,
                                game_key AS ('api:' || game_id), match_key AS ('api:' || match_id));
            CREATE TABLE bp_actions (game_id, game_key AS ('api:' || game_id), source_order, camp, action, hero_id, hero_name,
                                     turn_number, order_min, order_max);
            CREATE TABLE lineups (game_id, game_key AS ('api:' || game_id), camp, hero_id, hero_name);
        """)

        def read(*, before=date(2026, 10, 3), **kwargs):
            db.commit()
            return load_history(start=date(2026, 9, 1), before=before, database=path, **kwargs)

        yield db, read


def game(db, gid, *, match=None, number=1, teams=("A", "B"), league="20260003", day="2026-09-01",
         override=None):
    db.execute("INSERT OR IGNORE INTO leagues VALUES (?, '合成赛事')", (league,))
    db.execute("INSERT OR IGNORE INTO matches VALUES (?, ?, ?, ?)",
               (match or gid, league, day + " 15:00:00", day + " 18:00:00"))
    db.execute("INSERT INTO games VALUES (?, ?, ?, ?, ?, 'turn_ranges', 'count_complete')",
               (gid, match or gid, number, *teams))
    double_picks = (6, 8, 18)
    for i, (camp, kind) in enumerate(TURNS, 1):
        hero = (override or {}).get(i, str(number * 100 + i))
        name = f"英雄{hero}"
        turn = i - sum(start < i for start in double_picks)
        low, high = (i - 1 if i - 1 in double_picks else i), (i + 1 if i in double_picks else i)
        db.execute("INSERT INTO bp_actions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (gid, i, camp, kind, hero, name, turn, low, high))
        if kind == "pick":
            db.execute("INSERT INTO lineups VALUES (?, ?, ?, ?)", (gid, camp, hero, name))


@pytest.mark.parametrize("end", [None, "2026-09-01 15:00:00", "2026-10-03 00:00:00", "bad"])
def test_finished_before_cutoff_even_when_whitelisted(archive, end):
    db, read = archive
    game(db, "crosses")
    db.execute("UPDATE matches SET end_time=?", (end,))
    assert read(match_ids=("crosses",)) is None


def test_latest_event_does_not_fall_back_and_whitelist_limits_every_field(archive):
    db, read = archive
    game(db, "summer")
    game(db, "other", override={5: "900"})
    game(db, "missing", number=2)
    game(db, "peak", day="2026-10-02", league="20260004")
    db.execute("UPDATE games SET order_status='blind_pick', bp_status='partial' WHERE game_id='peak'")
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


def test_verified_turns_override_source_order_and_preserve_double_pick_groups(archive):
    db, read = archive
    game(db, "flip")
    db.execute("UPDATE bp_actions SET source_order=21-source_order")
    assert read().drafts[0].heroes[4:7] == ("105", "106", "107")
    db.execute("UPDATE bp_actions SET order_min=7 WHERE source_order=14")
    assert read().skipped == 1


@pytest.mark.parametrize("change", [
    "UPDATE games SET order_status='not_observed'",
    "UPDATE bp_actions SET turn_number=NULL WHERE source_order=5",
    "UPDATE bp_actions SET turn_number=6 WHERE source_order=5",
    "UPDATE bp_actions SET hero_id=NULL, hero_name='' WHERE source_order=5",
    "UPDATE bp_actions SET camp=2 WHERE source_order=5",
    "DELETE FROM bp_actions WHERE source_order=1",
])
def test_unverified_or_inconsistent_turns_do_not_fall_back_to_source_order(archive, change):
    db, read = archive
    game(db, "invalid")
    db.execute(change)
    assert read().skipped == 1


def test_empty_bans_keep_their_slots_without_occupying_a_hero(archive):
    db, read = archive
    game(db, "empty")
    db.execute("UPDATE bp_actions SET hero_id=NULL, hero_name='' WHERE source_order IN (1, 3)")
    history = read()
    draft, = history.drafts
    assert draft.heroes[:5] == (None, "102", None, "104", "105")
    assert len(history.names) == 18 and None not in history.names


def test_partial_game_preserves_team_usage_after_side_swap(archive):
    db, read = archive
    game(db, "first", match="M", override={5: "581"})
    db.execute("DELETE FROM bp_actions WHERE source_order=1")
    db.execute("UPDATE games SET bp_status='partial'")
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
    game(db, "ban-used", match="M", number=2, teams=("B", "A"), override={1: "581"})
    game(db, "pick-used", match="M", number=3, override={5: "582"})
    game(db, "same-game", override={5: "581", 11: "585"})
    game(db, "wrong-team", teams=("A", None))
    game(db, "lineup")
    db.execute("UPDATE lineups SET hero_id='999' WHERE game_id='lineup' AND hero_id='105'")
    result = read()
    assert [d.game_id for d in result.drafts] == ["first"]
    assert result.skipped == 5
