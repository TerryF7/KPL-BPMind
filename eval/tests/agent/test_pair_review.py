"""合成的会商评估用例，不用模型密钥或历史比赛。"""

import asyncio

import pytest

from bpmind.draft.pair_review import prepare_review
from bpmind.schemas import DraftReviewRequest
from eval.agent.pair_review import audit, check_reviews, compare, exercise
from kpl_core.rules import TURNS


def sample(turn=18):
    lanes = {5: "中路", 6: "打野", 7: "对抗路", 8: "游走", 9: "打野", 10: "中路", 17: "发育路",
             18: "发育路", 19: "对抗路", 20: "发育路", 21: "游走"}
    if turn == 6:
        lanes[18] = lanes[20] = "中路"
    actions = [dict(side="blue" if camp == 1 else "red", kind=kind, heroId=str(i), hero=f"英雄{i}",
                    lanes=[lanes[i]] if i in lanes else None) for i, (camp, kind) in enumerate(TURNS[:turn - 1], 1)]
    roster = [dict(id=str(i), name=f"英雄{i}") for i in [*range(1, turn), *range(18, 22)]]
    req = DraftReviewRequest(mode="draftReview", strategy="dual", roster=roster, blueSpent=[], redSpent=[], context=dict(
        game=1, bestOf=5, globalBP=True, gameVersion="合成", turn=turn, phase="双选", history=actions,
        team="A", side="blue" if TURNS[turn - 1][0] == 1 else "red", kind="pick", legalHeroes=[
            dict(**item, roles=[], lanes=[lanes[int(item["id"])]]) for item in roster[turn - 1:]]))
    req.context._lane_sample = dict(games=20, league="合成", name="合成",
                                    counts={str(i): {role: 1} for i, role in lanes.items()})
    return req


def test_offline_budget_and_missing_options():
    request = sample()
    empty = sample()
    empty.context.history[4].lanes = []
    report = asyncio.run(compare([(request, None), (empty, None)]))
    assert report["audit"]["empty_18"] == 1
    adaptive = report["groups"]["adaptive"]
    assert adaptive["calls"] == 1 + report["audit"].get("dual_windows", 0)
    assert adaptive["delivered"] == 1 and adaptive["samples"] == 2
    for mode, calls in (("A", 0), ("B", 1), ("C", 2), ("C_equal", 2), ("B_equal", 1)):
        row = report["groups"][mode]
        assert row["samples"] == 2 and row["delivered"] == 1 and row["calls"] == calls
        if mode in ("C", "C_equal", "B_equal"):
            assert row["verified_refs"] > 0 and row["extra_refs_vs_B"] == 0


def test_red_pool_and_five_lane_completion_audited_independently():
    request = sample()
    prepared = prepare_review(request)
    audit(request, prepared)
    with pytest.raises(ValueError, match="分路"):
        audit(request, prepared, {h.id: set() for h in request.context.legal_heroes})
    next(f for f in prepared.options[0].facts if f.id.endswith("_last")).text = "错误的统计"
    with pytest.raises(ValueError, match="末选"):
        audit(request, prepared)


def test_reject_cross_role_and_cross_option_evidence():
    request = sample()
    prepared = prepare_review(request)
    result, _, _ = asyncio.run(exercise(prepared, "C", {h.id: h.name for h in request.roster}))
    opponent = next(r for r in result.reviews if r.role == "opponent")
    refs = opponent.refs
    opponent.refs = [opponent.option_id + "_contest"]
    with pytest.raises(ValueError, match="末选"):
        check_reviews(prepared, result)
    opponent.refs = refs
    review = result.reviews[0]
    for option in prepared.options:
        wrong = next(f for f in option.facts if f.role != review.role or option.id != review.option_id)
        review.refs = [wrong.id]
        with pytest.raises(ValueError, match="引用"):
            check_reviews(prepared, result)


def test_contested_uses_first_lane_when_counts_tie():
    request = sample(6)
    ctx = request.context
    ctx.history[4].lanes = ["中路", "游走"]
    ctx.lane_sample["counts"]["5"] = {"中路": 10, "游走": 10}
    prepared = prepare_review(request)
    assert any("中路" in option.lanes for option in prepared.options)
    audit(request, prepared)


def test_missing_counts_are_audited_in_last_pick():
    request = sample()
    counts = request.context.lane_sample["counts"]
    del counts["21"]
    request.context.legal_heroes[-1].lanes = []
    prepared = prepare_review(request)
    audit(request, prepared)
    last = next(f for f in prepared.options[0].facts if f.id.endswith("_last"))
    assert "另有 1 名" in last.text
    last.text = last.text.replace("另有 1 名", "另有 0 名")
    with pytest.raises(ValueError, match="末选"):
        audit(request, prepared)


def test_dual_only_for_known_differences_before_review():
    from bpmind.draft.pair_review import review_route

    prepared = prepare_review(sample())
    assert len(prepared.options) >= 2
    for option in prepared.options:
        option._contest_lanes = None
        option._last_fits = None
        option._last_legal = None
    first, second = prepared.options[:2]
    first._contest_lanes = frozenset()
    first._last_fits = 0
    assert review_route(18, "adaptive", prepared).execution == "single"
    second._contest_lanes = frozenset({"打野"})
    assert review_route(18, "adaptive", prepared).execution == "dual"
    second._contest_lanes = frozenset()
    second._last_fits = 1
    assert review_route(18, "adaptive", prepared).execution == "dual"
    second._last_fits = 0
    assert review_route(18, "adaptive", prepared).execution == "single"


def test_reasoning_control_only_changes_effort():
    from bpmind.agent import pair_review
    from bpmind.services import telemetry
    from eval.agent.pair_review import Script

    class Capture(Script):
        model_name = "gpt-6-luna"

        def bind(self, **params):
            options.append(params.copy())
            params.pop("reasoning_effort", None)
            return super().bind(**params)

    request = sample()
    prepared = prepare_review(request)
    names = {h.id: h.name for h in request.roster}
    options = []
    for low in (True, False):
        with telemetry.tracing():
            asyncio.run(pair_review.run_review(prepared, Capture(2000), names=names, effort="low" if low else None))
    assert len(options) == 4
    for low, default in zip(options[:2], options[2:], strict=True):
        assert low.pop("reasoning_effort") == "low"
        assert low == default
    with telemetry.tracing() as trace:
        asyncio.run(pair_review.run_review(prepared, Capture(4000), names=names, single=True, output_limit=4000))
    assert trace.requests == 1 and len(options) == 5
    assert "reasoning_effort" not in options[-1]
    assert options[-1]["max_tokens"] == sum(opt["max_tokens"] for opt in options[2:4])
