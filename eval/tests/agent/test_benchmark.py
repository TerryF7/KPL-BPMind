"""离线验证同题配对、数据范围和故障恢复。"""

import asyncio

import pytest

from eval.agent.benchmark.report import check, comparison, evaluate
from eval.agent.benchmark.run import ask, broad
from eval.agent.benchmark.tasks import CURRENT, PREVIOUS, gold, position, tasks
from eval.agent.cases.replay import cases


@pytest.fixture(scope="module")
def expected():
    return gold()


def test_units_and_gold(expected):
    normal = [t for t in tasks() if not t.variant and not t.fault]
    assert len(normal) == len(set(t.name for t in normal)) == 39
    assert sum(len(t.steps) for t in normal) == 42
    assert expected[CURRENT]["鲁班大师"] == ["525", 77, 114]
    assert expected[PREVIOUS]["鲁班大师"] == ["525", 31, 243]
    assert expected["top"] == {"夏洛特": 19, "关羽": 12, "曹操": 10}
    with pytest.raises(ValueError, match="题面"):
        evaluate({"plan": "other"}, tasks(), expected)


def test_broad_group_excludes_replay():
    replay = cases()[0].turns[0].context
    with pytest.raises(ValueError, match="受限"):
        broad("review", replay, "2025年夏季赛", None)
    assert len(broad("review", position(), "2025年夏季赛", None).queries) == 5


@pytest.mark.parametrize("item", tasks()[:5], ids=lambda item: item.variant or "comma")
def test_mixed_variants_require_both_scopes(item, expected):
    step, = item.steps
    row = asyncio.run(ask("C", step, [], ""))
    assert check(step, row, expected) == []
    assert row["requests"] == 0 and row["poolId"] and row["reviewId"]
    assert check(step, row | {"heroes": row["heroes"][:1]}, expected)
    assert check(step, row | {"facts": []}, expected)


@pytest.mark.parametrize("item", [t for t in tasks() if t.name == "comparison"], ids=lambda t: t.fault or "complete")
def test_cross_season_injection(item, expected):
    step, = item.steps
    row = asyncio.run(ask("C", step, [], item.fault))
    assert not check(step, row, expected, item.fault)
    partial = item.fault == "partial"
    assert not comparison(row, expected, not partial)
    assert not comparison(row | {"reviewId": False}, expected, partial)


def test_legacy_mixed_keeps_request_order_and_fails_missing_candidates(expected):
    from eval.agent.benchmark.run import HERO, legacy_trace

    classify = dict(step="model", classifier=True)
    selection = dict(step="model", classifier=False, selected=HERO, has_result=False, tools=[HERO], snapshot=False)
    result = dict(step="model", classifier=False, selected=None, has_result=True, tools=[], snapshot=False)
    draft = dict(step="model", classifier=False, selected=None, has_result=False, tools=[], snapshot=True)
    trace = legacy_trace([classify, selection, result, draft], [HERO])
    assert trace["route"] == "mixed"
    assert [s["step"] for s in trace["steps"]] == ["model", "route", "model", HERO, "model", "model"]
    assert legacy_trace([selection, result], [HERO])["route"] == "review"
    assert legacy_trace([selection, result, draft], [HERO])["route"] == "mixed"
    step = tasks()[0].steps[0]
    row = dict(trace=trace, failure=None, poolId=False, reviewId=True,
               scope=dict(leagueId=CURRENT, topic="hero", hero="525"),
               facts=[["蓝方可一抢时选用鲁班大师", "77/114（67.5%）", 77, 114]])
    assert check(step, row, expected) == ["缺少完整合法名单"]


def test_ablation_ignores_route_only(expected):
    step = tasks()[0].steps[0]
    row = asyncio.run(ask("C", step, [], ""))
    row["trace"]["route"] = "agent"
    assert check(step, row, expected) == ["意图不完整"]
    assert not check(step, row, expected, check_route=False)
    for key in ("facts", "heroes"):
        assert check(step, row | {key: []}, expected, check_route=False)


def test_current_candidate_route_requires_local_evidence_without_requests(expected):
    step, = next(t.steps for t in tasks() if t.name == "pool-0")
    row = asyncio.run(ask("C", step, [], ""))
    assert not check(step, row, expected, local_pools=True)
    assert check(step, row, expected)  # 冻结的模型查询协议不变。
    for mutation in ({"requests": 1}, {"poolId": False}, {"heroes": []}, {"lane": "打野"}):
        assert check(step, row | mutation, expected, local_pools=True)
