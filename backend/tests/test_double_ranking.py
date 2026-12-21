"""双选共现只来自决策前同一窗口，受限题面和关闭偏好时保留基础推荐。"""

import pytest

from backend.tests.test_pair_evidence import fact, request_at
from bpmind.draft.decision import _rank
from bpmind.draft.lanes import fitted_options, recommendation_gaps
from bpmind.draft.pair_review import prepare_review
from bpmind.draft.scoring import _context_factor
from bpmind.history.advice import Season
from bpmind.schemas import BPReference
from kpl_core.rules import WINDOWS


def test_joint_frequency_keeps_rounds_separate_and_shrinks_sparse_pairs():
    data = Season(names={"103": "丙", "102": "乙", "101": "甲"})
    for n in (6, 7):
        data.windows[n] = 100
        data.chosen[n, "101"] = data.chosen[n, "102"] = 20
    data.double_picks[6, ("101", "102")] = 6
    assert data.double_factors(6) == {("101", "102"): 2}
    assert data.double_factors(7) == {("101", "102"): .5}
    assert data.double_factors(16) == {}
    assert Season().double_factors(6) == {}


def test_conditioning_uses_ally_and_directed_later_pick_only():
    data = Season(mass=100)
    assert _context_factor(data, "101", [], []) == 1
    data.picks.update({"101": 20, "102": 20, "103": 20})
    data.allies["101", "102"] = 5
    data.versus["101", "103"] = 6
    data.versus["103", "101"] = 50
    assert _context_factor(data, "101", ["102"], ["103"]) == pytest.approx((9 / 6) * (10 / 5))


@pytest.mark.parametrize("turn", [6, 8, 18])
def test_joint_ranking_and_evidence_use_the_same_unordered_pair(monkeypatch, turn):
    request = request_at(turn)
    ctx = request.context
    ctx.bp_reference = BPReference(decisionDate="2026-09-29")
    ctx.phase = "合成窗口偏好"
    data = Season(names={h.id: h.name for h in request.roster}, mass=100, known=100, games=100)
    n = WINDOWS.index((turn, turn + 1)) + 1
    data.windows[n] = 100
    for h in ctx.legal_heroes:
        data.chosen[n, h.id] = data.picks[h.id] = 20
    pair = ("102", "103")
    data.double_picks[n, pair] = 7.5
    data.double_games[n, pair] = 9
    data.allies[pair] = data.allies["101", "102"] = 12
    data.together[pair] = data.together["101", "102"] = 15
    monkeypatch.setenv("BPMIND_CHOICE", "1")
    monkeypatch.setattr("bpmind.history.advice.season", lambda _: data)
    plan = _rank(ctx, True)
    assert set(plan.options[0].hero_ids) == set(pair)
    assert set(plan.options[1].hero_ids) == {"101", "102"}
    assert "一起选出 9 局" in plan.options[0].evidence
    plain = _rank(ctx, False).options[0]
    assert set(plain.hero_ids) == {"101", "102"} and "一起选出" not in plain.evidence
    ctx.legal_heroes.reverse()
    option = prepare_review(request).options[0]
    assert option.hero_ids == plan.options[0].hero_ids
    assert "同队 15 局" in fact(option, "duo")
    assert f"第 {turn}–{turn + 1} 手一起选出 9 局" in fact(option, "duo")


def test_primary_only_generation_matches_exhaustive_assignment_when_lanes_are_unique():
    request = request_at(18, forms=True)
    ctx = request.context
    gaps = recommendation_gaps(ctx, ctx.side)
    def options(recommend):
        return [(sorted((h.id, lane) for h, lane in group), support)
                for group, support in fitted_options(ctx, gaps, recommend=recommend)]

    assert options(True) == options(False) == [([("102", "游走"), ("581", "中路")], 1.0)]
    missing = next(h for h in ctx.legal_heroes if not h.lanes)
    assert not list(fitted_options(ctx, gaps, anchor=missing))
