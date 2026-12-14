"""用固定核验版核对语料覆盖、证据与输出保护。"""

import json
import sqlite3
from collections import Counter
from contextlib import closing

import pytest

from scripts import export_jsonl


def test_export_matches_games_and_verified_turns(tmp_path):
    path = tmp_path / "corpus" / "games.jsonl"
    database = export_jsonl.resolve_database()
    counts = export_jsonl.export(None, path)
    assert counts == Counter(result=11269, bp=11269)
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        games = db.execute("""
            SELECT game_key, game_id, bp_status, order_status, g.source_url, m.source_url
            FROM games AS g JOIN matches AS m USING (match_key)
            ORDER BY m.start_time, match_key, game_number, game_key
        """).fetchall()
        empty_bans = dict(db.execute("""
            SELECT game_key, count(*) FROM bp_actions WHERE action='ban' AND hero_id IS NULL
            GROUP BY game_key
        """))
    assert sum(empty_bans.values()) == 58
    with path.open(encoding="utf-8") as stream:
        for key, gid, status, order, battle, schedule in games:
            result = json.loads(next(stream))
            assert result["doc_id"] == f"game:{gid or key}:result"
            assert result["kind"] == "result" and result["sources"] == [battle, schedule]
            assert result["metadata"].get("game_id") == gid
            assert result["metadata"]["game_key"] == key
            assert result["metadata"]["usage"] == "retrospective"
            assert result["metadata"]["bp_status"] == status
            assert result["metadata"]["order_status"] == order
            assert ("巅峰对决" in result["text"]) == (status == "partial")
            assert status in {"count_complete", "partial"}
            if gid == "34406913_35_1570107904":
                assert "妖刀" in result["text"] and "1dao" not in result["text"]

            bp = json.loads(next(stream))
            assert bp["doc_id"] == f"game:{gid or key}:bp"
            assert bp["kind"] == "bp" and bp["sources"] == [battle, schedule]
            assert bp["metadata"].get("game_id") == gid
            assert None not in bp["metadata"]["hero_ids"]
            text = bp["text"]
            assert "最终阵容：" not in text
            assert text.count("空 Ban") == empty_bans.get(key, 0)
            assert ("双方盲选" in text) == (status == "partial")
            if order == "turn_ranges":
                assert text.count("内部先后未知") == 3
                assert "第7轮（第8–9手，内部先后未知）" in text
            elif status != "partial":
                assert "禁选顺序未知" in text
            if result["metadata"]["league_id"] == "20190002":
                assert order == ("blind_pick" if status == "partial" else "turn_ranges")
            if gid == "488047105_27_1628339429":
                # 补录的蓝方空 Ban 的 source_order 为 16，实际为第 3 手。
                assert text.splitlines()[3] == "第3轮（第3手）：蓝方空 Ban。"
        assert not stream.read()


def test_mismatched_database_does_not_create_output(tmp_path):
    database = tmp_path / "other.sqlite3"
    database.write_bytes(b"wrong version")
    output = tmp_path / "games.jsonl"
    with pytest.raises(ValueError, match="SHA-256"):
        export_jsonl.export(database, output)
    assert not output.exists()


def test_export_does_not_overwrite_a_different_corpus(tmp_path, monkeypatch):
    output = tmp_path / "previous.jsonl"
    output.write_bytes(b"original")
    monkeypatch.setattr(export_jsonl, "documents", lambda db: [{"kind": "result"}])
    with pytest.raises(ValueError, match="已有其他内容"):
        export_jsonl.export(None, output)
    assert output.read_bytes() == b"original"
    assert list(tmp_path.iterdir()) == [output]


def test_partial_export_is_never_published(tmp_path, monkeypatch):
    def interrupted(db):
        yield {"kind": "result"}
        raise OSError("模拟磁盘错误")

    monkeypatch.setattr(export_jsonl, "documents", interrupted)
    with pytest.raises(OSError, match="模拟磁盘错误"):
        export_jsonl.export(None, tmp_path / "games.jsonl")
    assert not list(tmp_path.iterdir())
