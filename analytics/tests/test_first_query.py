"""在空目录里验证首次问答，既不读取开发机报告，也不改写正式快照。"""

import asyncio
import json

import pytest

from analytics import catalog, web
from bpmind.history.tournament import LookupProblem, query
from bpmind.schemas import ChatRequest
from bpmind.services.stream import chat_frames
from bpmind.services.telemetry import tracing


@pytest.fixture(autouse=True)
def empty_reports(monkeypatch, tmp_path):
    monkeypatch.setattr(catalog, "REPORTS", tmp_path)
    monkeypatch.setattr(web, "REPORTS", tmp_path)


async def ask(question):
    request = ChatRequest.model_validate({
        "context": {"game": 1, "turn": 1, "team": "A", "side": "blue", "kind": "ban", "phase": "合成",
                    "bestOf": 3, "globalBP": True, "gameVersion": "合成", "history": [], "legalHeroes": []},
        "messages": [{"role": "user", "content": question}],
    })
    frames = [json.loads(line) async for line in chat_frames(request, lambda: pytest.fail("本地问题不应连接模型"))]
    progress = [frame["status"] for frame in frames[:-1] if frame["step"] == "analytics_init"]
    return frames[-1]["answer"], progress


def test_first_queries_share_build_and_reuse_result(monkeypatch):
    build = web.build_snapshot
    calls = []

    def counted():
        calls.append(1)
        return build()

    monkeypatch.setattr(web, "build_snapshot", counted)
    rate = "2025 年夏季赛鲁班大师的一抢率是多少？"
    comparison = "北京 WB 梓墨在 2025 年夏季赛普通局最常使用的三名英雄是谁？比较这些英雄在本届和上一届夏季赛的一抢率。"

    async def concurrent():
        return await asyncio.gather(ask(rate), ask(comparison), asyncio.to_thread(query, "id", "2026年总", "event"))

    (first, progress), (other, steps), event = asyncio.run(concurrent())
    assert progress == steps == ["running", "ok"]
    assert first["analyticsEvidence"]["leagueId"] == "20250002"
    assert "上一届" in other["reply"] or "上届" in other["reply"]
    assert event.leagueId == "20260004"
    assert calls == [1]
    stamp = web.snapshot_path().stat().st_mtime_ns
    repeated, progress = asyncio.run(ask(rate))
    assert first["reply"] == repeated["reply"] and not progress
    assert web.web_snapshot().stat().st_mtime_ns == stamp and calls == [1]


def test_compatible_full_report_skips_build(monkeypatch, tmp_path):
    from analytics.report import build

    path = tmp_path / "full"
    build(path, "20260004", 0)
    monkeypatch.setattr(catalog, "full_candidates", lambda: iter([(path / "events.sqlite3", "full")]))
    monkeypatch.setattr(web, "build_snapshot", lambda: pytest.fail("已有可用全量统计"))
    assert query("id", "2026年总", "event").leagueId == "20260004"
    assert not web.snapshot_path().exists()


def test_failed_build_releases_lock_and_next_question_retries(monkeypatch):
    calls = []

    def fail():
        calls.append(1)
        raise OSError("private path")

    monkeypatch.setattr(web, "build_snapshot", fail)
    for _ in range(2):
        with tracing() as trace, pytest.raises(LookupProblem, match="初始化失败") as exc:
            query("id", "2026年总", "event")
        assert "private" not in str(exc.value)
        assert [s["status"] for s in trace.steps if s["step"] == "analytics_init"] == ["running", "failed"]
        assert not web.snapshot_path().exists()
    assert len(calls) == 2


def test_non_review_question_and_invalid_event_do_not_build(monkeypatch):
    monkeypatch.setattr(web, "build_snapshot", lambda: pytest.fail("无需生成统计"))
    assert asyncio.run(ask("双方分路"))[1] == []
    with pytest.raises(LookupProblem):
        query("id", "不存在的赛事", "event")
    assert not web.snapshot_path().exists()
