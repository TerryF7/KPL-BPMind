"""用真实咨询入口核对多轮历史、异常拦截与并发隔离。"""

import asyncio

import pytest

from eval.agent import runner
from eval.agent.cases import load
from eval.agent.trace import Budget


def test_conversation_keeps_last_three_nonlocal_pairs(monkeypatch):
    case = next(c for c in load("synthetic", "mock") if c.id == "synthetic-change")
    received = []
    consult = runner.coach.consult

    async def inspect(request, connect):
        received.append(request.messages)
        return await consult(request, connect)

    monkeypatch.setattr(runner.coach, "consult", inspect)
    rows = asyncio.run(runner.run_case(case, Budget(None)))
    assert all(r.status == "ok" for r in rows)
    assert not rows[2].connected and not rows[2].calls
    assert len(received[-1]) == 7
    for message, i in zip(received[-1][:-1:2], (1, 3, 4), strict=True):
        assert message.role == "user" and message.content.endswith(case.turns[i].question)
    assert rows[0].heroes == ["101", "104"] and rows[-1].heroes == ["104"]
    assert rows[-1].history_ok and rows[-1].calls[0].snapshot_matches


def test_review_scope_and_mixed_isolation():
    for case in load("review", "mock"):
        rows = asyncio.run(runner.run_case(case, Budget(None)))
        for i, (turn, row) in enumerate(zip(case.turns, rows, strict=True)):
            assert row.status == "ok" and row.scope == turn.scope
            assert all(call.isolated for call in row.calls)
            assert turn.facts.items() <= {row.facts[index] for index in row.shown}
            if i:
                assert row.history_ok and row.calls[0].prior_scope == bool(turn.scope)
            if turn.route == "mixed":
                first, second, third = row.calls
                assert first.required and second.has_result and not second.snapshot
                assert third.snapshot_matches and not third.tools and not third.has_result
                assert row.recommendation_ids == ["525"]


def test_same_call_id_concurrent():
    cases = {c.id: c for c in load("synthetic", "mock")}

    async def parallel():
        return await asyncio.gather(*(runner.run_case(cases[f"synthetic-{key}"], Budget(2))
                                      for key in ("all", "auto-lookup")))

    (a,), (b,) = asyncio.run(parallel())
    assert a.evidence_id and a.evidence_id == b.evidence_id
    assert a.runtime.traceId != b.runtime.traceId
    assert a.runtime.budget["tokens"] is None
    assert a.heroes == ["101", "102", "103", "104"] and b.heroes == ["101", "104"]
    for row in (a, b):
        execution, = row.executions
        assert execution.status == "success" and execution.call_id == row.citation == row.evidence_id
        assert any(step.callId == row.citation and step.step == "citation" for step in row.runtime.steps)


@pytest.mark.parametrize("case", [c for c in load("synthetic", "mock") if c.turns[0].fault], ids=lambda c: c.id)
def test_injected_faults(case):
    turn, = case.turns
    obs, = asyncio.run(runner.run_case(case, Budget(None)))
    assert obs.status == turn.expected_status and not obs.answered
    executed = turn.fault in {"repeat", "bad_citation", "bad_hero"}
    assert len(obs.executions) == int(executed)
    assert len(obs.calls) == 1 + executed
    attempts = sum(len(call.attempts) for call in obs.calls)
    assert attempts == ({"omitted": 0, "timeout": 0, "provider": 0, "repeat": 2, "parallel": 2}.get(turn.fault, 1))


def test_local_analytics_can_be_followed_without_a_model():
    from eval.agent.schemas import Case, Turn

    original = load("review", "mock")[0].turns[0].context
    case = Case(id="local-scope", suite="review", turns=[
        Turn(context=original, route="review", question=text)
        for text in ("2025 年夏季赛鲁班大师的一抢率是多少？", "那上一届呢？")
    ])
    first, second = asyncio.run(runner.run_case(case, Budget(0)))
    assert not first.connected and not second.connected
    assert first.scope == dict(leagueId="20250002", topic="hero", hero="525")
    assert second.scope == dict(leagueId="20240002", topic="hero", hero="525")
