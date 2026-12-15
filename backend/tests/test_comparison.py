"""用合成复盘库验收跨届图，不依赖真实数据文件或模型配置。"""

import asyncio
import sqlite3
import threading
from contextlib import closing
from time import monotonic

import pytest

from bpmind.agent import comparison as graph
from bpmind.history import comparison as history
from bpmind.history.tournament import LookupProblem
from bpmind.schemas import BPReference, ChatRequest
from bpmind.services.telemetry import tracing


@pytest.fixture
def question():
    return ChatRequest.model_validate({
        "context": {"game": 1, "turn": 1, "team": "A", "side": "blue", "kind": "ban", "phase": "合成",
                    "bestOf": 3, "globalBP": True, "gameVersion": "合成", "history": [], "legalHeroes": []},
        "messages": [{"role": "user", "content": "合成跨届问题"}],
    })


@pytest.fixture
def pool(tmp_path, monkeypatch):
    path = tmp_path / "report.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE heroes(league,hero,name,eligible_first_picks,available_first);
            CREATE TABLE teams(league,team,name);
            CREATE TABLE players(league,team,player,regular,pool_size);
            CREATE TABLE mastery(league,team,player,hero,lane,games);
            INSERT INTO teams VALUES ('2','9','合成队');
            INSERT INTO players VALUES ('2','9','合成选手',13,4);
            INSERT INTO mastery VALUES ('2','9','合成选手','10','中路',2),
                ('2','9','合成选手','10','游走',3), ('2','9','合成选手','11','游走',4),
                ('2','9','合成选手','9','游走',2), ('2','9','合成选手','88','游走',2);
            INSERT INTO heroes VALUES ('2','10','甲',1,4), ('2','11','乙',3,4), ('2','9','丙',0,4),
                ('2','88','丁',2,4), ('1','10','甲',2,4), ('1','11','乙',1,4), ('1','9','丙',0,4);
        """)
    snapshot = history.Snapshot(path, history._stamp(path), ("2", "1"))
    events = (("2", "本届"), ("1", "上届"))

    def load(league, team, player):
        with closing(history.connect(path)) as db:
            report = history.Report(db, {"league": "2", "name": "本届"}, 0, "test", set())
            return history._aggregate(db, report, snapshot, events, team, player)

    monkeypatch.setattr(graph, "prepare_comparison", lambda league: None)
    monkeypatch.setattr(graph, "player_pool", load)
    return load("2", "9", "合成选手")


def run(question):
    with tracing() as trace:
        answer = asyncio.run(graph.compare_player(question, league="2", team="9", player="合成选手"))
    return answer, trace.export()


def test_prior_dependencies_and_cache(question, pool):
    assert [row[0] for row in pool.heroes] == ["10", "11", "9", "88"]
    answer, trace = run(question)
    assert "4 名英雄，13 局" in answer.reply
    assert "11/13" in answer.reply and "丁同为 2 局" in answer.reply
    assert "-25.00 个百分点" in answer.reply and "+50.00 个百分点" in answer.reply
    assert len([fact for fact in answer.analyticsEvidence.facts if "一抢率" in fact.label]) == 6
    assert sum(s["status"] == "running" for s in trace["steps"]) == 7
    assert all(s["deps"] == ["player_pool"] for s in trace["steps"] if s["step"].startswith("hero_"))
    other, repeated = run(question)
    assert sum(s["status"] == "cached" for s in repeated["steps"]) == 6
    assert answer.analyticsEvidence.callId != other.analyticsEvidence.callId
    assert answer.reply == other.reply
    with pytest.raises(PermissionError):
        history.read_rate(pool.snapshot, "3", "10")
    pool.snapshot.path.touch()
    with pytest.raises(OSError):
        history.read_rate(pool.snapshot, "2", "10")


@pytest.mark.parametrize("error,attempts,partial", [
    (LookupProblem("无记录"), 1, True), (TimeoutError(), 2, True), (TimeoutError(), 2, False),
])
def test_retry_and_partial_results(question, pool, monkeypatch, error, attempts, partial):
    keys = []

    def flaky(snapshot, league, hero):
        keys.append((league, hero))
        if (league, hero) == ("1", "10") and (partial or keys.count(("1", "10")) == 1):
            raise error
        return history.read_rate(snapshot, league, hero)

    monkeypatch.setattr(graph, "read_rate", flaky)
    answer, trace = run(question)
    assert len(keys) == 5 + attempts
    assert ("部分完成" in answer.reply) is partial
    assert ("甲 · 本届减上一届" in answer.reply) is not partial
    assert "乙 · 本届减上一届" in answer.reply
    assert trace["status"] == ("partial" if partial else "ok")
    assert sum(s["status"] == "retry" for s in trace["steps"]) == attempts - 1


def test_zero_denominator_and_single_event(question, pool, monkeypatch):
    from dataclasses import replace

    only = replace(pool, events=pool.events[:1])
    monkeypatch.setattr(graph, "player_pool", lambda *_: only)
    monkeypatch.setattr(graph, "read_rate", lambda *_: history.Rate(0, 0, monotonic()))
    answer, trace = run(question)
    assert "未找到上一届" in answer.reply and "无有效机会" in answer.reply
    assert "百分点" not in answer.reply and trace["status"] == "partial"


def test_replay_denied_and_ambiguous_player(question, pool, monkeypatch):
    def ambiguous(*args):
        raise LookupProblem("请指定所属战队。")

    monkeypatch.setattr(graph, "player_pool", ambiguous)
    answer, trace = run(question)
    assert trace["status"] == "clarify" and not answer.analyticsEvidence
    question.context.bp_reference = BPReference(decisionDate="2026-10-10", leagueId="20260004")
    answer, trace = run(question)
    assert trace["status"] == "blocked" and len(trace["steps"]) == 1


def test_parallel_cancel_suppresses_remaining_calls(question, pool, monkeypatch):
    gate = threading.Event()
    calls = []

    async def cancel():
        started = asyncio.Event()
        loop = asyncio.get_running_loop()

        def wait(*args):
            calls.append(args)
            if len(calls) == graph.CONCURRENCY:
                loop.call_soon_threadsafe(started.set)
            gate.wait(timeout=3)
            return history.Rate(0, 4, monotonic())

        monkeypatch.setattr(graph, "read_rate", wait)
        task = asyncio.create_task(graph.compare_player(question, league="2", team="9", player="合成选手"))
        try:
            await asyncio.wait_for(started.wait(), 2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            gate.set()
        assert len(calls) == graph.CONCURRENCY

    asyncio.run(cancel())


def test_permanent_denial_is_never_retried(question, pool, monkeypatch):
    def denied(*args):
        raise PermissionError("scope")

    monkeypatch.setattr(graph, "read_rate", denied)
    answer, trace = run(question)
    assert "部分完成" in answer.reply and "百分点" not in answer.reply
    assert sum(s["status"] == "blocked" for s in trace["steps"]) == 6
    assert not any(s["retry"] for s in trace["steps"])


def test_exhausted_tool_budget_and_no_failure_cache(question, pool, monkeypatch):
    def expired(*args):
        raise TimeoutError

    monkeypatch.setattr(graph, "read_rate", expired)
    answer, trace = run(question)
    assert not any("百分点" in row.label for row in answer.analyticsEvidence.facts)
    assert sum(s["status"] == "retry" for s in trace["steps"]) == 6
    assert sum(s["status"] == "running" for s in trace["steps"]) == 13
    # 失败不会填入 lru_cache，下次要重新读取数据库。
    misses = history._rate.cache_info().misses
    for _ in range(2):
        with pytest.raises(LookupProblem):
            history.read_rate(pool.snapshot, "2", "9999")
    assert history._rate.cache_info().misses == misses + 2


def test_sqlite_progress_interrupt_is_request_scoped(pool):
    cancel = threading.Event()
    with history.query_limit(cancel, monotonic() + 3):
        with pytest.raises(TimeoutError):
            with history._open(pool.snapshot.path) as db:
                cancel.set()
                db.execute("""
                    WITH RECURSIVE seq(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM seq WHERE x < 10000)
                    SELECT max(x) FROM seq
                """).fetchone()
                pytest.fail("已取消的长查询不应完成")
        with pytest.raises(TimeoutError):
            with history._open(pool.snapshot.path):
                pytest.fail("取消后不应启动排队查询")
    assert history.read_rate(pool.snapshot, "1", "10").hits == 2
