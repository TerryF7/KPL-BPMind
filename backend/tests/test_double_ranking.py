"""双选共现只来自决策前同一窗口，受限题面和关闭偏好时保留基础推荐。"""

import pytest

from backend.tests.test_pair_evidence import fact, request_at
from bpmind.draft.decision import _rank
from bpmind.draft.double import DoublePreference, alternatives
from bpmind.draft.lanes import fitted_options, recommendation_gaps
from bpmind.draft.pair_review import prepare_review
from bpmind.draft.scoring import Candidate, _context_factor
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


def test_team_pair_share_accounts_for_games_and_ignores_unseen_teams():
    data = Season(mass=100)
    pair = "101", "102"
    data.allies[pair] = 20
    data.team_mass.update({"20": 20, "30": 40})
    data.team_pairs["20", pair] = data.team_pairs["30", pair] = 4
    assert data.team_factors("20")[pair] == 1.5
    assert data.team_factors("30")[pair] == 1
    assert data.team_factors("other") == data.team_factors(None) == {}


@pytest.mark.parametrize(("turn", "team"), [(6, "30"), (8, "20"), (18, "20")])
def test_team_effect_and_evidence_follow_side_not_roster_order(monkeypatch, turn, team):
    request = request_at(turn)
    ctx = request.context
    ctx.bp_reference = BPReference(decisionDate="2026-09-28")
    ctx.phase = "合成战队组合"
    data = Season(names={h.id: h.name for h in request.roster}, teams={"20": "甲", "30": "乙"},
                  mass=100, known=100, games=100)
    data.team_mass.update({"20": 20, "30": 20})
    n = WINDOWS.index((turn, turn + 1)) + 1
    data.windows[n] = 100
    for h in ctx.legal_heroes:
        data.chosen[n, h.id] = data.picks[h.id] = 20
    preferred = ("102", "103")
    for pair in (preferred, ("101", "102")):
        data.allies[pair] = data.together[pair] = 12
    data.team_pairs[team, preferred] = 3.5
    data.team_pair_games[team, preferred] = 5
    monkeypatch.setenv("BPMIND_CHOICE", "1")
    monkeypatch.setattr("bpmind.history.advice.season", lambda _: data)
    plan = _rank(ctx, True)
    assert set(plan.options[0].hero_ids) == set(preferred)
    assert set(_rank(ctx, False).options[0].hero_ids) == {"101", "102"}
    text = f"{data.teams[team]}当年在同一局使用这两人 5 次"
    assert text in plan.options[0].evidence
    option = prepare_review(request).options[0]
    assert set(option.hero_ids) == set(preferred)
    assert text in fact(option, "duo")


def test_late_role_support_and_opportunities_do_not_affect_opening():
    data = Season(mass=100)
    data.windows.update({6: 100, 15: 100, 16: 100, 17: 100})
    data.chosen[16, "a"] = data.chosen[16, "b"] = 10
    data.chosen[17, "b"] = 10
    data.blocked[15, "b"] = 20
    data.by_lane["b", "中路"].picks = 20
    data.by_lane["b", "游走"].picks = 2
    late = DoublePreference(data, 16, None, [])
    early = DoublePreference(data, 6, None, [])
    assert early.hero_factor("a", "中路", 0, .1, 1) == early.hero_factor("b", "中路", 0, .1, 1)
    assert late.hero_factor("b", "中路", 0, .1, 1) == pytest.approx((21 / 290 / .1) ** .5 * 25 / 110)
    assert late.hero_factor("b", "中路", 0, .1, 1) > late.hero_factor("b", "游走", 0, .1, 1)


def test_diversity_keeps_the_leader_and_only_swaps_close_alternatives():
    def candidate(score, ids):
        return Candidate(score, tuple(ids), ("中路", "游走"), None, None)

    first, second, third = candidate(101, "ab"), candidate(100, "ac"), candidate(99, "ad")
    near, weak = candidate(92, "ef"), candidate(91, "gh")
    assert alternatives([first, second, third, near, weak], 3) == [first, near, second]
    assert alternatives([first, second, third, candidate(90, "ef")], 3) == [first, second, third]
    assert alternatives([first], 3) == [first]
    assert alternatives([], 3) == []


def test_late_backup_preserves_first_two_and_respects_both_score_floors():
    def pair(score, ids):
        return Candidate(score, tuple(ids), ("中路", "游走"), None, None)

    trio = [pair(120, "ab"), pair(110, "ac"), pair(100, "ad")]
    repeated, fallback, fresh = pair(95, "ae"), pair(85, "fb"), pair(80, "gh")
    ranked = [*trio, repeated, fallback, fresh]
    assert alternatives(ranked, 3) == trio
    assert alternatives(ranked, 3, late=True) == [*trio[:2], fresh]
    assert alternatives(ranked, 2, late=True) == trio[:2]
    # 分数达不到原第三组的 80% 时不强行替换。
    assert alternatives([*trio, repeated, pair(79, "gh")], 3, late=True) == trio
    # 即使可以多覆盖一人，也不能越过替代方案间的 92% 门槛。
    stronger = pair(90, "fb")
    assert alternatives([*trio, stronger, fresh], 3, late=True) == [*trio[:2], stronger]
    diverse = [*trio[:2], pair(100, "fb")]
    assert alternatives([*diverse, fresh], 3, late=True) == diverse
    assert alternatives(trio[:2], 3, late=True) == trio[:2]
