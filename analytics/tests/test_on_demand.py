"""单届按需复盘使用临时目录和固定发布库。模型工具参数通过合成请求提供。"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from analytics import catalog, report, web
from bpmind.agent.review import _prepare, _review
from bpmind.history import reports
from bpmind.history.tournament import LookupProblem, query
from bpmind.schemas import BPReference, Context, TeamReview
from bpmind.services.routing import TurnPolicy, plan_turn, report_draws
from bpmind.services.telemetry import tracing


@pytest.fixture(autouse=True)
def empty(monkeypatch, tmp_path):
    monkeypatch.setattr(catalog, "REPORTS", tmp_path)
    monkeypatch.setattr(web, "REPORTS", tmp_path)


def runtime(draws, previous=False):
    scope = TeamReview(topic="team", leagueId="20260004", team="10003") if previous else None
    policy = TurnPolicy("none", (), "analytics", "20260004", "previous" if previous else None,
                        scope.leagueId if scope else None, scope, draws)
    turn = SimpleNamespace(policy=policy, position=SimpleNamespace(bp_reference=None))
    return SimpleNamespace(context=turn, tool_call_id="test")


def test_cold_fit_and_resampling_reuse_one_event(monkeypatch):
    builds = []
    build = report.build

    def counted(folder, league, draws):
        builds.append((league, draws))
        return build(folder, league, draws)

    monkeypatch.setattr(report, "build", counted)

    async def cold():
        return await asyncio.gather(*(_review(runtime(0), "team", team="重庆狼队") for _ in range(3)))

    answers = asyncio.run(cold())
    assert all(stats.leagueId == "20260004" and stats.callId == "test" for _, stats in answers)
    assert builds == [("20260004", 0)]
    assert all("分位" not in row.value for row in answers[0][1].facts)
    assert query("basic", "20260004", "event").leagueId == "20260004"
    assert not web.snapshot_path().exists()

    with tracing() as trace:
        _, interval = asyncio.run(_review(runtime(500), "team", team="重庆狼队"))
    assert [s["status"] for s in trace.steps if s["step"] == "report_interval"] == ["running", "ok"]
    assert any("5%–95% 分位" in f.value for f in interval.facts)
    assert any("500 次" in note for note in interval.notes)
    for draws in (0, 500):
        with tracing() as cached:
            _, hero = asyncio.run(_review(runtime(draws), "hero", hero="鲁班大师", turn=None))
        assert not cached.steps
        assert any("校正关联" in f.label and "分位" in f.value for f in hero.facts)
    assert builds == [("20260004", 0), ("20260004", 500)]


def test_same_league_across_workers_and_version_change(monkeypatch):
    job = reports.Request("20260004", "2026年KPL年度总决赛", 54, 244, 0)
    with ThreadPoolExecutor(2) as pool:
        a, b = list(pool.map(lambda _: job.prepare(), range(2)))
    assert a == b == job.find()
    assert reports.Request(job.league, job.name, 54, 244, 500).find() is None
    assert reports.Request(job.league, job.name, 54, 245, 0).find() is None
    monkeypatch.setattr(catalog, "MODEL_VERSION", catalog.MODEL_VERSION + 1)
    assert job.find() is None and a.is_file()


def test_previous_edition_is_resolved_once():
    _, evidence = asyncio.run(_review(runtime(0, previous=True), "team", team="ignored"))
    assert evidence.leagueId == "20250003" and evidence.scope.team == "10003"


def test_interval_followup_keeps_scope_and_cannot_open_restricted_history():
    ctx = Context(game=1, turn=1, team="A", side="blue", kind="ban", phase="合成",
                  bestOf=3, globalBP=True, gameVersion="合成", history=[], legalHeroes=[])
    prior = TeamReview(topic="team", leagueId="20250002", team="10001")
    policy = plan_turn(ctx, "那重抽区间呢？", prior)
    assert policy.report_draws == 500 and policy.repeat == prior and policy.league == prior.leagueId
    assert policy.queries == ("team",)
    ctx.bp_reference = BPReference(decisionDate="2026-10-10", leagueId="20260004")
    assert plan_turn(ctx, "那重抽区间呢？", prior).history != "analytics"


def test_timeout_and_cancel_do_not_reset_normal_budget(monkeypatch):
    from time import sleep
    monkeypatch.setattr(reports, "WAIT_SECONDS", .01)
    with tracing() as trace, pytest.raises(LookupProblem, match="超时"):
        asyncio.run(_prepare(SimpleNamespace(draws=500, prepare=lambda: sleep(.1))))
    assert [s["status"] for s in trace.steps if s["step"] == "report_interval"] == ["running", "timeout"]


def test_failed_fit_does_not_poison_cache_or_expose_path(monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(report, "build", lambda *_: (_ for _ in ()).throw(OSError("private-path")))
        text, error = asyncio.run(_review(runtime(0), "team", team="狼队"))
        assert isinstance(error, LookupProblem) and "生成失败" in text and "private-path" not in text
    _, result = asyncio.run(_review(runtime(0), "team", team="狼队"))
    assert result.leagueId == "20260004"


def test_local_fit_wait_preserves_query_budget_and_cancellation(monkeypatch):
    import threading
    from time import sleep
    from bpmind.services import coach, telemetry

    gate = threading.Event()
    job = SimpleNamespace(draws=0, prepare=lambda: sleep(.15))

    async def scenario(*_):
        await _prepare(job)
        return "ready"

    monkeypatch.setitem(telemetry.LIMITS, "ms", 80)
    monkeypatch.setattr(coach, "_consult", scenario)

    async def run():
        with tracing() as trace:
            assert await coach.consult(None, None) == "ready"
        assert trace.report_ms >= 100 and trace.export()["budget"]["ms"] > 0
        job.prepare = lambda: gate.wait(2)
        task = asyncio.create_task(coach.consult(None, None))
        try:
            await asyncio.sleep(.01)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            gate.set()

    asyncio.run(run())


@pytest.mark.parametrize(("question", "draws"), [
    ("2026 年总狼队的胜率", None), ("2026 年总狼队的赛段表现", 0),
    ("2026 年总蓝方一抢盾山后，红方常拿钟馗吗？", 0),
    ("鲁班大师的校正表现，不用重抽", 0), ("重抽区间呢", 500), ("对手校正 BT 稳定吗", 500),
])
def test_cost_follows_question(question, draws):
    assert report_draws(question) == draws
