"""验证网页与 Pages 构建使用同一版完整赛事快照。"""

import sqlite3
from contextlib import closing

import pytest

from bpmind.dataset import VERSION
from scripts.analytics_web import read, web_snapshot


def test_web_matches_static_export_and_separates_pick_populations():
    snapshot = web_snapshot()
    stamp = snapshot.stat().st_mtime_ns
    files = read("all")
    assert read("index") == files["index"]
    assert read("20190001") is None
    event = next(e for e in files["index"] if e["league"] == "20260002")
    assert (event["regular"], event["blind"], event["blue"]) == (184, 4, 104)
    data = read("20260002")
    assert data == files["20260002"]
    assert len(data["teams"]) == event["kpl_teams"] == 20
    assert len(data["players"]) == event["kpl_players"]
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
