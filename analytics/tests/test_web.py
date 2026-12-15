"""验证网页与 Pages 构建使用同一版完整赛事快照。"""

import sqlite3
from contextlib import closing
from datetime import date

import pytest

from kpl_core.dataset import VERSION, connect
from kpl_core.lanes import annual_lanes
from analytics.web import read, web_snapshot


def test_calendar_year_includes_january_games_from_the_previous_cup():
    with closing(connect()) as db:
        sample = annual_lanes(db, 2026, date(2027, 1, 1))
    # 2025 挑战者杯跨年决赛、春季赛、挑战者杯、夏季赛、年度总决赛。
    assert sample["name"] == "2026年全年赛事"
    assert sample["games"] == 5 + 569 + 184 + 557 + 238
    assert sample["counts"]["549"] == {"打野": 37, "对抗路": 1}


def test_web_matches_static_export_and_separates_pick_populations(tournaments):
    snapshot = web_snapshot()
    stamp = snapshot.stat().st_mtime_ns
    files = read("all")
    assert read("index") == files["index"]
    assert {e["league"] for e in files["index"]} == tournaments.keys()
    assert read("20190001") == files["20190001"]
    assert read("20190000") is None
    qualifier = files["20190002"]
    assert {p["main_lane"] for p in qualifier["players"]} == {"分路未知"}
    assert {p["lane"] for p in qualifier["mastery"]} == {"分路未知"}
    assert sum(p["games"] for p in qualifier["players"]) == 540
    assert sum(p["games"] for p in qualifier["mastery"]) == 530
    for league, tournament in tournaments.items():
        sides = [side for game in tournament.games for side in game.teams]
        report = files[league]
        assert {r["team"] for r in report["teams"]} == {s.id for s in sides}
        assert {(r["team"], r["player"]) for r in report["players"]} == {
            (s.id, p.name) for s in sides for p in s.lineup
        }
    event = next(e for e in files["index"] if e["league"] == "20260002")
    assert (event["regular"], event["blind"], event["blue"]) == (184, 4, 104)
    data = read("20260002")
    assert data == files["20260002"]
    assert event["kpl_teams"] == 20
    assert len(data["teams"]) == event["entrants"] == 32
    assert len(data["players"]) == 163 > event["kpl_players"]
    assert sum(h["first_picks"] for h in data["heroes"]) == 184
    assert sum(h["eligible_first_picks"] for h in data["heroes"]) == event["pool_known"] == 103
    assert sum(h["blind_picks"] for h in data["heroes"]) == 40
    assert snapshot.stat().st_mtime_ns == stamp


def test_web_rejects_mismatched_snapshot(tmp_path):
    path = tmp_path / "synthetic.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE source(version TEXT, sha256 TEXT)")
        db.execute("INSERT INTO source VALUES (?, 'wrong')", (VERSION,))
        db.commit()
    with pytest.raises(ValueError, match="摘要不符"):
        read("all", path)


def test_web_skips_models_and_matches_full_report(finals, monkeypatch):
    from analytics import report
    from analytics.teams import strength
    from analytics.web import detail

    def project(draws):
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            for name, rows in report.tables(finals, draws):
                report.append_rows(db, finals.id, name, rows)
            return detail(db, finals.id)

    expected = project(0)

    def unexpected(*args, **kwargs):
        pytest.fail("网页统计不应调用复盘模型")

    monkeypatch.setattr(report, "analyze", unexpected)
    monkeypatch.setattr(strength, "fit", unexpected)
    monkeypatch.setattr(report, "conditional", unexpected)
    assert project(None) == expected


@pytest.mark.parametrize("field", ["ANALYTICS_VERSION", "WEB_SCHEMA_VERSION"])
def test_cache_versions_are_independent(field, monkeypatch):
    from analytics import web

    previous = web.web_snapshot()
    monkeypatch.setattr(web, field, getattr(web, field) + 1)
    assert web.snapshot_path() != previous
    with pytest.raises(ValueError, match="版本不符"):
        web.read("index", previous)
