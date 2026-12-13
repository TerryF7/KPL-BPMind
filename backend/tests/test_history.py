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


def test_lanes_exclude_unknown_from_share_but_count_duplicate_labels():
    rows = query_hero_lanes(hero_name="盾山", league_id="20190001")
    lanes = {row["position_name"]: row for row in rows}
    roam = lanes["游走"]
    assert (roam["total_appearances"], roam["known_appearances"]) == (127, 123)
    assert roam["repeated_lane_appearances"] == 30
    assert roam["share_of_known"] == pytest.approx(78 / 123)
    assert lanes[None]["appearances"] == 4 and lanes[None]["share_of_known"] is None


def test_missing_database_is_not_created(tmp_path):
    missing = tmp_path / "missing.sqlite3"
    with pytest.raises(sqlite3.OperationalError):
        query_hero_lanes(hero_name="盾山", database=missing)
    assert not missing.exists()


def test_partner_base_counts_both_sides_of_each_complete_game():
    report = query_hero_relations("盾山", start=date(2026, 8, 1), before=date(2026, 9, 30))
    assert (report["games"], report["skipped"]) == (158, 1)
    pair, = [r for r in report["rows"] if r["kind"] == "partner" and r["heroIds"] == ["155"]]
    assert (pair["hits"], pair["opportunities"]) == (23, 28)
    assert (pair["baseHits"], pair["baseOpportunities"]) == (30, 316)


def test_cli_lane_end_date_inclusive_and_relation_turn_filter(capsys):
    main(["hero-lanes", "--hero-id", "509", "--league-id", "20260003",
          "--start", "2026-09-12", "--end", "2026-09-12"])
    lane, = json.loads(capsys.readouterr().out)
    assert (lane["position_name"], lane["appearances"]) == ("游走", 1)
    main(["bp-relations", "--hero", "盾山", "--start", "2026-08-01", "--before", "2026-09-30",
          "--turn", "10"])
    rows = json.loads(capsys.readouterr().out)["rows"]
    assert rows and all(r["turns"] == [10] for r in rows)


def test_cli_rejects_over_sixty_days():
    with pytest.raises(SystemExit) as exc:
        main(["bp-relations", "--hero", "盾山", "--start", "2026-08-01", "--before", "2026-10-01"])
    assert exc.value.code == 2
