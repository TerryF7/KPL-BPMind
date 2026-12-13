"""用固定核验版核对语料覆盖、证据与输出保护。"""

import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing

import pytest

from scripts import export_jsonl


def test_export_matches_game_and_evidence_ids(tmp_path):
    path = tmp_path / "corpus" / "games.jsonl"
    database = export_jsonl.DATABASE
    counts = export_jsonl.export(database, path)
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        games = db.execute("""
            SELECT game_id, is_peak_showdown, league_id, julianday(series_start) AS started
            FROM games ORDER BY started IS NULL, started, match_id, game_number IS NULL, game_number, game_id
        """).fetchall()
        with_bp = {gid for gid, in db.execute("SELECT DISTINCT game_id FROM bp_actions")}
        evidence = defaultdict(set)
        for gid, eid in db.execute("SELECT game_id, evidence_id FROM bp_evidence"):
            evidence[gid].add(eid)
        windows = {gid for gid, in db.execute(
            "SELECT DISTINCT game_id FROM bp_actions WHERE verified_order_from < verified_order_to"
        )}
    assert counts == Counter(result=len(games), bp=len(with_bp))
    assert evidence and windows
    with path.open(encoding="utf-8") as stream:
        for gid, blind, league, _ in games:
            result = json.loads(next(stream))
            assert result["doc_id"] == f"game:{gid}:result"
            assert result["kind"] == "result" and result["sources"]
            assert result["metadata"]["game_id"] == gid
            assert result["metadata"]["usage"] == "retrospective"
            assert ("巅峰对决" in result["text"]) == (blind == 1)
            if league[:4] in {"2019", "2020"}:
                assert result["metadata"]["lane_source"] == "api"
                assert "lane_review_keys" not in result["metadata"]
            if gid in with_bp:
                bp = json.loads(next(stream))
                assert bp["doc_id"] == f"game:{gid}:bp"
                assert bp["kind"] == "bp" and bp["sources"]
                assert bp["metadata"]["game_id"] == gid
                assert set(bp["metadata"]["evidence_ids"]) == evidence[gid]
                assert ("内部先后未知" in bp["text"]) == (gid in windows)
                assert "最终阵容：" not in bp["text"]
        assert not stream.read()


def test_mismatched_database_does_not_create_output(tmp_path):
    database = tmp_path / "other.sqlite3"
    database.write_bytes(b"wrong version")
    output = tmp_path / "games.jsonl"
    with pytest.raises(ValueError, match="版本清单"):
        export_jsonl.export(database, output)
    assert not output.exists()


def test_export_does_not_overwrite_a_different_corpus(tmp_path, monkeypatch):
    output = tmp_path / "previous.jsonl"
    output.write_bytes(b"original")
    monkeypatch.setattr(export_jsonl, "documents", lambda db: [{"kind": "result"}])
    with pytest.raises(ValueError, match="已有其他内容"):
        export_jsonl.export(export_jsonl.DATABASE, output)
    assert output.read_bytes() == b"original"
    assert list(tmp_path.iterdir()) == [output]


def test_partial_export_is_never_published(tmp_path, monkeypatch):
    def interrupted(db):
        yield {"kind": "result"}
        raise OSError("模拟磁盘错误")

    monkeypatch.setattr(export_jsonl, "documents", interrupted)
    with pytest.raises(OSError, match="模拟磁盘错误"):
        export_jsonl.export(export_jsonl.DATABASE, tmp_path / "games.jsonl")
    assert not list(tmp_path.iterdir())
