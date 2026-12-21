"""自然问法扩展集只在显式选择时加载，保留原来的逐轮评分边界。"""

import asyncio
from collections import Counter

import pytest
from kpl_core import dataset

from eval.agent import records
from eval.agent.cases import load
from eval.agent.runner import Budget, run_case
from eval.agent.scoring import score


def test_diverse_is_independent_and_explicit(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("扩展题生成不能调用被测路由、历史查询或网络")

    monkeypatch.setattr(dataset, "_download", forbidden)
    monkeypatch.setattr("bpmind.history.tournament.query", forbidden)
    monkeypatch.setattr("bpmind.services.routing.plan_turn", forbidden)
    tasks = load("diverse", "mock")
    turns = [t for c in tasks for t in c.turns]
    assert len(tasks) == 32 and sum(len(c.turns) > 1 for c in tasks) == 6
    assert len({t.question for t in turns}) == len(turns) == 38
    assert Counter(t.route for t in turns) == {"review": 19, "agent": 6, "direct": 8, "mixed": 3, "local": 2}
    assert sum(t.max_calls for t in turns) == 92
    assert records.plan_key(tasks) == records.plan_key(load("diverse", "live"))
    assert records.data_key("diverse") == records.data_key("review")
    for mode, expected in (("mock", 124), ("live", 115)):
        original = load("all", mode)
        assert len(original) == expected
        assert not {c.id for c in tasks}.intersection(c.id for c in original)


def test_diverse_facts_keep_orientation_scope_and_each_requested_metric():
    tasks = {c.id: c.turns for c in load("diverse", "mock")}
    assert tasks["diverse-enemy-front"][0].facts == {"张飞 对阵 海月 胜率": "11/31（35.5%）"}
    assert tasks["diverse-enemy-reverse"][0].facts == {"海月 对阵 张飞 胜率": "20/31（64.5%）"}
    current, previous = tasks["diverse-hero-cao"]
    assert (current.scope["leagueId"], previous.scope["leagueId"]) == ("20260004", "20250003")
    assert current.facts == {"曹操 普通局胜率": "48/78（61.5%）"}
    assert previous.facts == {"曹操 普通局胜率": "39/70（55.7%）"}
    assert tasks["diverse-hero-zhang"][0].facts == {"张飞 普通局胜率": "39/75（52.0%）", "张飞 选用 / 禁用": "75 / 46"}
    assert tasks["diverse-hero-hai"][0].facts["海月 选用 / 禁用"] == "58 / 139"


def test_diverse_changed_position_and_empty_lane():
    tasks = {c.id: c for c in load("diverse", "mock")}
    before, after = asyncio.run(run_case(tasks["diverse-pool-change"], Budget(None)))
    assert before.heroes == ["509", "171"] and after.heroes == ["171"]
    assert after.history_ok and after.calls[0].snapshot_matches
    empty, = asyncio.run(run_case(tasks["diverse-pool-empty"], Budget(None)))
    assert empty.heroes == []


def test_diverse_tactics_reuse_prefix_and_reject_illegal_recommendations():
    positions = {c.id: c.turns[0].context for c in load("replay", "mock") if c.id.endswith("-pool")}
    for task in load("diverse", "mock"):
        turn = task.turns[0]
        if turn.route != "direct":
            continue
        assert turn.context == positions[task.id.removeprefix("diverse-tactic-") + "-pool"]
        assert turn.recommendation and not turn.facts and not turn.allowed
        obs, = asyncio.run(run_case(task, Budget(None)))
        assert score(task, obs).metrics["identified"]
        obs.recommendation_ids = [turn.context.history[0].hero_id]
        rejected = score(task, obs)
        assert rejected.metrics["illegal"] and not rejected.metrics["success"]
