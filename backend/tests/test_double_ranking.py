"""双选共现只来自决策前同一窗口，受限题面和关闭偏好时保留基础推荐。"""

import pytest

from backend.tests.test_pair_evidence import fact, request_at
from bpmind.draft.decision import _rank
from bpmind.draft.double import DoublePreference, alternatives
from bpmind.draft.lanes import fitted_options, recommendation_gaps
from bpmind.draft.late import fill_history, prior_for, supported
from bpmind.draft.pair_review import prepare_review
from bpmind.draft.scoring import Candidate, Ranking, _context_factor
from bpmind.history.advice import Season
from bpmind.model.round import tactical_reason
from bpmind.schemas import BPReference, Hero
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


def test_pair_cutoff_preserves_late_challengers_and_ties():
    # 前十二组同分。后来的组合中，一组远低于门槛，另一组靠搭档加成反超。
    ctx = request_at(6).context
    lanes = {"100": "游走", **{str(i): "中路" for i in range(101, 115)}}
    ctx.legal_heroes = [Hero(id=h, name=h, roles=[], lanes=[lane]) for h, lane in lanes.items()]
    ctx.lane_sample["counts"].update({h: {lane: 20} for h, lane in lanes.items()})
    data = Season(mass=100)
    data.windows[6] = 100
    data.picks.update(dict.fromkeys(lanes, 20))
    data.allies["100", "114"] = 15
    prior = {"113": .001, "114": .09}
    choices = dict(round=6, rows=[dict(heroId=h, turn=prior.get(h, .1)) for h in lanes])
    ranking = Ranking(ctx, ctx.side, data, choices)
    gaps = recommendation_gaps(ctx, ctx.side)
    exhaustive = ranking._top(gaps, 14)
    assert len(exhaustive) == 14
    assert exhaustive[0].ids == ("100", "114")
    assert exhaustive[-1].ids == ("100", "113")
    assert ranking._top(gaps, 12) == exhaustive[:12]

    # 无年度样本时沿用题面顺序枚举，后出现的同分小 ID 仍能入围。
    ctx._lane_sample = None
    ctx.legal_heroes[1:] = reversed(ctx.legal_heroes[1:])
    plain = Ranking(ctx, ctx.side, None, None)
    assert [c.ids for c in plain.best(gaps, 3)] == [("100", "101"), ("100", "102"), ("100", "103")]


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
    text = f"{data.teams[team]}在参考期内同一局使用这两人 5 次"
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


def test_late_ranking_balances_total_score_coverage_and_shared_heroes():
    def pair(score, ids):
        return Candidate(score, tuple(ids), ("中路", "游走"), None, None)

    trio = [pair(120, "ab"), pair(110, "ac"), pair(100, "ad")]
    repeated, fallback, fresh = pair(95, "ae"), pair(85, "fb"), pair(80, "gh")
    ranked = [*trio, repeated, fallback, fresh]
    assert alternatives(ranked, 3) == trio
    assert alternatives(ranked, 3, late=True) == [*trio[:2], fresh]
    assert alternatives(ranked, 2, late=True) == trio[:2]
    # 仅在三组共用一人时允许第三组下探至 70%，优先最高分的独立备选。
    backup = pair(70, "gb")
    assert alternatives([*trio, repeated, backup, pair(69, "hi")], 3, late=True) == [*trio[:2], backup]
    assert alternatives([*trio, repeated, pair(69, "gh")], 3, late=True) == trio
    # 多覆盖一人不能抵消 10 分的差距。
    stronger = pair(90, "fb")
    assert alternatives([*trio, stronger, fresh], 3, late=True) == [*trio[:2], stronger]
    diverse = [*trio[:2], pair(100, "fb")]
    assert alternatives([*diverse, fresh], 3, late=True) == diverse
    assert alternatives([*diverse, pair(79, "gh")], 3, late=True) == diverse
    assert alternatives(trio[:2], 3, late=True) == trio[:2]
    # 第二组也可以替换，前提是两组备选合计更好。
    third = pair(108, "ad")
    alternative = pair(107, "fc")
    assert alternatives([*trio[:2], third, alternative], 3, late=True) == [trio[0], third, alternative]


def test_priority_only_promotes_close_pairs_and_preserves_backup_order():
    data = Season(mass=100)
    data.picks.update(a=20, b=80, c=20, d=5)
    early = DoublePreference(data, 6, None, [])
    late = DoublePreference(data, 16, None, [])
    first, second, third = [
        Candidate(score, ("a", h), ("中路", "游走"), None, None)
        for h, score in zip("bcd", (100, 95, 80))
    ]
    selected = [first, second, third]
    assert early.prioritize(selected) == [second, first, third]
    assert late.prioritize(selected) == selected
    data.picks["b"] = 200
    at_floor = [first, third]
    assert early.prioritize(at_floor) == [third, first]
    below = [first, third._replace(score=79)]
    assert early.prioritize(below) == below
    assert early.prioritize([]) == []
    # 缺样本不能当作冷门加分，同分也不改变原顺序。
    data.picks["c"] = 0
    assert early.prioritize(selected) == selected
    data.picks["c"] = data.picks["b"]
    tied = [first, second._replace(score=100)]
    assert early.prioritize(tied) == tied


def test_late_candidate_uses_supported_secondary_role_with_correct_fact(monkeypatch):
    req = request_at(18)
    ctx = req.context
    ctx.bp_reference = BPReference(decisionDate="2026-09-28")
    ctx.legal_heroes[1].lanes = ["中路", "游走"]
    ctx.lane_sample["counts"]["102"] = {"中路": 12, "游走": 3}
    monkeypatch.setattr("bpmind.history.advice.season", lambda _: Season())
    plan = _rank(ctx, False)
    assert "次分路游走 3 局" in plan.options[0].evidence
    assert "走游走（次分路 3 局）" in fact(prepare_review(req).options[0], "fit")
    ctx.lane_sample["counts"]["102"]["中路"] = 13
    assert not _rank(ctx, False).options
    assert supported(["中路", "游走"], {"中路": 5, "游走": 2}) == ["中路"]


def test_late_confirmed_flex_is_an_explicit_assumption(monkeypatch):
    req = request_at(18)
    ctx = req.context
    ctx.bp_reference = BPReference(decisionDate="2026-09-28")
    ctx.history[4].lanes = ["中路", "打野"]
    ctx.lane_sample["counts"]["5"] = {"中路": 12, "打野": 5}
    monkeypatch.setattr("bpmind.history.advice.season", lambda _: Season())
    pick = _rank(ctx, False).options[0]
    assert "假设英雄5走打野" in pick.reason
    assert "假设英雄5走打野" in tactical_reason(pick, "先补齐两路")
    assert "假设英雄5走打野" in fact(prepare_review(req).options[0], "fit")
    assert ctx.history[4].lanes == ["中路", "打野"]


def test_prior_only_fills_missing_confirmed_roles_for_matching_heroes(monkeypatch):
    ctx = request_at(18).context
    ctx.bp_reference = BPReference(decisionDate="2025-02-12")
    ctx.lane_sample.update(league="2025", games=30)
    del ctx.lane_sample["counts"]["5"]
    ctx.history[4].lanes = []
    old = Season(names={"5": "英雄5"}, games=100, mass=100)
    old.pick_games["5"] = 5
    old.appearances["20", "5", "打野", "选手"] = 3
    monkeypatch.setattr("bpmind.draft.late.season_for", lambda ref: old if ref.cutoff.year == 2025 else None)
    assert fill_history(ctx).history[4].lanes == ["打野"]
    assert not ctx.history[4].lanes
    assert "历史窗口" in _rank(ctx, False).options[0].reason
    old.pick_games["5"] = 6
    assert not fill_history(ctx).history[4].lanes
    old.pick_games["5"] = 5
    old.names["5"] = "同编号异名"
    assert not fill_history(ctx).history[4].lanes
    ctx.lane_sample["games"] = 60
    assert prior_for(ctx) is None


def test_cross_year_observations_are_already_in_the_snapshot():
    history = Season(mass=30, games=30)
    history.windows[16] = 30
    late = DoublePreference(history, 16, None, [])
    args = ("101", "中路", 0, .1, 1)
    initial = late.hero_factor(*args)
    history.chosen[16, "101"] = 3
    history.by_lane["101", "中路"].picks = 6
    score = late.hero_factor(*args)
    assert score > initial
    history.games = 60
    assert late.hero_factor(*args) == score
