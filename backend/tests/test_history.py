"""核验版比赛库的时间边界、换边消耗、分路分母和离线查询入口。"""

import json
import sqlite3
from datetime import date

import pytest

from bpmind.history.__main__ import main
from bpmind.history.drafts import load_history
from bpmind.history.lanes import query_hero_lanes
from bpmind.history.relations import query_hero_relations


def test_before_excludes_first_day_of_new_event():
    start = date(2026, 9, 1)
    summer = load_history(start=start, before=date(2026, 10, 2))
    assert summer.league_id == "20260003"
    assert min(d.day for d in summer.drafts) == start
    finals = load_history(start=start, before=date(2026, 10, 3))
    assert finals.league_id == "20260004"
    assert {d.day for d in finals.drafts} == {date(2026, 10, 2)}
    assert len(finals.drafts) == 10


def test_series_filter_and_team_usage_after_swapping_sides():
    scope = {"start": date(2026, 10, 6), "before": date(2026, 10, 7)}
    assert load_history(**scope, match_ids=()) is None
    history = load_history(**scope, match_ids=("2026100601",))
    first, second, _ = history.drafts
    assert {d.match_id for d in history.drafts} == {"2026100601"}
    assert set(history.names) == {hero for d in history.drafts for hero in d.heroes}
    assert first.teams == second.teams[::-1]
    # 首局蓝方选用的五名英雄在第二局归红方消耗，首局禁用不计入消耗。
    assert second.used[1] == {"509", "157", "155", "126", "536"}
    assert second.used[0] == {"548", "312", "194", "549", "120"}


def test_verified_first_pick_precedes_the_source_array_leader():
    history = load_history(start=date(2026, 10, 22), before=date(2026, 10, 23), match_ids=("2026102201",))
    draft = history.drafts[0]
    # 接口第 5 行的夏洛特属于红方双选，第 6 行的海月才是蓝方首选。
    assert draft.game_id == "1054884368_15_1792663236"
    assert draft.heroes[4] == "521" and "536" in draft.heroes[5:7]


def test_previous_yuanliu_pick_does_not_invalidate_a_ban_of_another_form():
    history = load_history(start=date(2026, 7, 25), before=date(2026, 7, 26), match_ids=("2026072502",))
    first, second, third = history.drafts
    assert history.skipped == 0
    assert first.heroes[16] == "581"  # KSG 选坦克
    assert second.game_id == "48251408_38_1784972928" and second.heroes[0] == "585"  # 广州 TTG 禁辅助
    assert {"581", "585"} <= second.used[1]
    assert second.teams == third.teams[::-1] and {"581", "585"} <= third.used[0]


def test_unverified_lanes_and_report_only_appearances():
    row, = query_hero_lanes(hero_name="盾山", league_id="20190002")
    assert row["position_name"] is None and row["share_of_known"] is None
    assert row["total_appearances"] == row["missing_appearances"] == 9
    rows = query_hero_lanes(league_id="202100201")
    assert sum(row["appearances"] for row in rows) == 5410


def test_lane_filters_match_normalized_league_names_and_require_both_criteria():
    name = "2026 kpl 年度总决赛"
    expected = query_hero_lanes(league_id="20260004")
    assert expected and query_hero_lanes(league_name=name) == expected
    assert query_hero_lanes(league_name=name, league_id="20260004") == expected
    assert query_hero_lanes(league_name=name, league_id="20260003") == []
    assert query_hero_lanes(league_name="' OR 1=1 --") == []


def test_lane_date_range_matches_full_event_without_a_league_filter():
    # 此区间仅有年总，日期过滤和按届过滤应返回相同的英雄、分路及顺序。
    dates = dict(start=date(2026, 10, 2), end=date(2026, 11, 30))
    rows = query_hero_lanes(**dates)
    assert rows == query_hero_lanes(league_id="20260004")
    assert query_hero_lanes(hero_name="盾山", **dates) == [r for r in rows if r["hero_id"] == "509"]


def test_lanes_exclude_unknown_from_share_but_count_duplicate_labels(tmp_path):
    database = tmp_path / "lanes.sqlite3"
    db = sqlite3.connect(database)
    try:
        db.executescript("""
            CREATE TABLE leagues (league_id, league_name);
            CREATE TABLE matches (match_key, league_id, start_time);
            CREATE TABLE games (game_key, match_key);
            CREATE TABLE lineups (game_key, camp, hero_id, hero_name, position_name);
            INSERT INTO leagues VALUES ('1','合成赛事');
            INSERT INTO matches VALUES ('m','1','2021-01-01');
            INSERT INTO games VALUES ('a','m'),('b','m'),('c','m'),('d','m');
            INSERT INTO lineups VALUES ('a',1,'1','甲','游走'),('b',1,'1','甲','对抗路'),
                ('b',1,'2','乙','对抗路'),('c',1,'1','甲','未知'),('d',1,'1','甲',NULL);
        """)
    finally:
        db.close()
    rows = query_hero_lanes(hero_name="甲", database=database)
    lanes = {row["position_name"]: row for row in rows}
    roam = lanes["游走"]
    assert (roam["total_appearances"], roam["known_appearances"]) == (4, 2)
    assert lanes["对抗路"]["repeated_lane_appearances"] == 1
    assert roam["share_of_known"] == pytest.approx(1 / 2)
    assert lanes[None]["appearances"] == 2 and lanes[None]["share_of_known"] is None


def test_missing_database_is_not_created(tmp_path):
    missing = tmp_path / "missing.sqlite3"
    with pytest.raises(sqlite3.OperationalError):
        query_hero_lanes(hero_name="盾山", database=missing)
    assert not missing.exists()


def test_partner_base_counts_both_sides_of_each_complete_game():
    report = query_hero_relations("盾山", start=date(2026, 8, 1), before=date(2026, 9, 30))
    # 包含 2026081401 第五局蓝方第 14 手空 Ban。
    assert (report["games"], report["skipped"]) == (159, 0)
    pair, = [r for r in report["rows"] if r["kind"] == "partner" and r["heroIds"] == ["155"]]
    assert (pair["hits"], pair["opportunities"]) == (23, 28)
    assert (pair["baseHits"], pair["baseOpportunities"]) == (30, 318)


def test_cli_lane_end_date_inclusive_and_relation_turn_filter(capsys):
    main(["hero-lanes", "--hero-id", "509", "--league-id", "20260003",
          "--start", "2026-09-12", "--end", "2026-09-12"])
    lane, = json.loads(capsys.readouterr().out)
    assert (lane["position_name"], lane["appearances"]) == ("游走", 1)
    main(["bp-relations", "--hero", "盾山", "--start", "2026-08-01", "--before", "2026-09-30",
          "--turn", "10"])
    rows = json.loads(capsys.readouterr().out)["rows"]
    assert rows and all(r["turns"] == [10] for r in rows)


def test_cli_rejects_over_365_days():
    with pytest.raises(SystemExit) as exc:
        main(["bp-relations", "--hero", "盾山", "--start", "2025-09-30", "--before", "2026-10-01"])
    assert exc.value.code == 2


def test_cli_checks_explicit_database_before_reading(tmp_path, capsys):
    path = tmp_path / "unverified.sqlite3"
    path.write_bytes(b"wrong version")
    with pytest.raises(SystemExit) as exc:
        main(["hero-lanes", "--hero-name", "关羽", "--db", str(path)])
    assert exc.value.code == 2 and "SHA-256" in capsys.readouterr().err


def test_default_relation_scope_merges_verified_events_only_and_preserves_explicit_scope():
    from bpmind.schemas import BPReference
    from bpmind.tools.bp_relations import RelationLookup, hero_relations

    args = RelationLookup(hero="盾山", turn=None)
    merged = hero_relations(BPReference(decisionDate="2026-11-16"), args)
    summer = hero_relations(BPReference(decisionDate="2026-11-16", leagueId="20260003", start="2026-08-18"), args)
    assert merged["leagueId"] is None and merged["league"] == "2026年KPL夏季赛、2026年KPL年度总决赛"
    assert summer["leagueId"] == "20260003" and merged["games"] > summer["games"]
    assert merged["rows"] and all(1 <= r["latestMatchDaysAgo"] <= 365 for r in merged["rows"])
    assert all(r["windowGames"] <= r["hits"] <= r["opportunities"] for r in merged["rows"])
