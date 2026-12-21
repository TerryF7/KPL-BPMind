"""双选会商的合成局面。只检查局面投影和事实，不调用模型。"""

import pytest

from bpmind.draft.decision import decision
from bpmind.draft.pair_review import prepare_review
from bpmind.history.advice import Season
from bpmind.model.connection import CoachError
from bpmind.schemas import BPReference, DraftReviewRequest
from kpl_core.rules import TURNS


def request_at(turn=18, *, blue=(), red=(), forms=False):
    lanes = {5: "打野", 8: "发育路", 9: "对抗路", 6: "对抗路", 7: "打野", 10: "游走", 17: "发育路"}
    history = [dict(heroId=str(i), hero=f"英雄{i}", kind=kind, side="blue" if camp == 1 else "red",
                    lanes=[lanes[i]] if i in lanes else None)
               for i, (camp, kind) in enumerate(TURNS[:turn-1], 1)]
    candidates = {101: "中路", 102: "游走", 103: "中路", 104: None}
    if forms:
        candidates = {581: "中路", 582: "游走", 583: None, 102: "游走"}
    pool = list(candidates) + list(red)
    visible = [dict(id=str(i), name=f"英雄{i}", roles=[], lanes=[candidates[i]] if candidates.get(i) else [])
               for i in pool]
    roster = [dict(id=str(i), name=f"英雄{i}") for i in [*range(1, turn), *pool, *blue]]
    # 第二局模拟换边。蓝方映射 B，消耗仍只由本局阵营对应的前局选用决定。
    active = "blue" if TURNS[turn-1][0] == 1 else "red"
    ctx = dict(game=2 if blue else 1, bestOf=5, globalBP=True, turn=turn, side=active,
               team="B" if active == "blue" else "A", kind="pick", phase="合成", history=history,
               legalHeroes=visible, gameVersion="合成", blueTeamId="20", redTeamId="30",
               sharedPickIds=[str(i) for i in candidates] if blue else None)
    req = DraftReviewRequest(mode="draftReview", strategy="dual", context=ctx, roster=roster,
                            blueSpent=list(map(str, blue)), redSpent=list(map(str, red)))
    counts = {str(i): {lane: 10} for i, lane in {**lanes, **candidates, 201: "中路"}.items() if lane}
    req.context._lane_sample = dict(games=100, league="合成", name="合成分路", counts=counts)
    return req


def second_game():
    return request_at(blue=range(201, 206), red=range(301, 306))


def fact(option, suffix):
    return next(f.text for f in option.facts if f.id == option.id + "_" + suffix)


@pytest.mark.parametrize("turn", [6, 8, 18])
def test_pairs_are_unchanged_and_facts_are_scoped(turn):
    request = request_at(turn)
    result = prepare_review(request)
    assert result.status == "local" and not result.reviews
    assert f"第 {turn}–{turn+1} 手" in result.source
    plan = decision(request.context)
    assert plan.source in result.source
    assert result.options and [(o.hero_ids, o.lanes) for o in result.options] == [
        (o.hero_ids, o.lanes) for o in plan.options]
    keys = [f.id for o in result.options for f in o.facts]
    assert len(keys) == len(set(keys))
    for option in result.options:
        assert {f.role for f in option.facts} == {"lineup", "opponent"}
        assert all(f"英雄{h}" in fact(option, "fit") for h in option.hero_ids)
        assert (option.id + "_last" in keys) == (turn == 18)
        assert "双方争抢点" in fact(option, "contest")


def test_uses_opponent_pool_after_switch_and_does_not_count_unknowns_as_fits():
    result = prepare_review(second_game())
    # 红方仍能拿蓝方前局用过的 201（中路），103（中路）或 101（中路）留下一个。
    for option in result.options:
        assert "红方末选合法英雄 7 名，主分路可补位 2 名，另有 5 名缺少分路样本" in fact(option, "last")
        assert "英雄102" not in fact(option, "contest")  # 红方已有游走


def test_shared_identity_is_removed_for_all_forms_and_missing_data_is_not_zero():
    request = request_at(forms=True)
    only, = prepare_review(request).options
    assert set(only.hero_ids) == {"581", "102"}
    assert "合法英雄 0 名，主分路可补位 0 名" in fact(only, "last")
    request.context.history[5].lanes = []
    only, = prepare_review(request).options
    assert "主分路可补位未知" in fact(only, "last")
    assert "争抢点：未知" in fact(only, "contest")
    request.context.history[4].lanes = []
    empty = prepare_review(request)
    assert empty.status == "empty" and not empty.options and "分路资料不足" in empty.source


@pytest.mark.parametrize("change", [
    lambda r: r.blue_spent.pop(), lambda r: r.red_spent.__setitem__(2, "301"),
    lambda r: r.blue_spent.__setitem__(1, "5"), lambda r: r.red_spent.__setitem__(0, "1"),
    lambda r: r.roster.append(r.roster[0]), lambda r: r.roster.pop(),
    lambda r: r.context.legal_heroes.pop(), lambda r: setattr(r.context.legal_heroes[0], "name", "错名"),
    lambda r: setattr(r.context.history[3], "hero", "错名"),
    lambda r: r.context.shared_pick_ids.pop(), lambda r: setattr(r.context, "shared_pick_ids", None),
])
def test_inconsistent_snapshot_is_rejected_before_ranking(change):
    request = second_game()
    change(request)
    with pytest.raises(CoachError) as error:
        prepare_review(request)
    assert error.value.status == 422


def test_second_pick_reviews_only_the_remaining_slot():
    review = prepare_review(request_at(7))
    assert review.options and all(len(option.hero_ids) == 1 for option in review.options)


def test_spent_forms_block_each_other_but_a_ban_does_not():
    request = second_game()
    for index, hero in enumerate(("581", "582")):
        request.blue_spent[index] = hero
        request.roster[-5+index].id = hero
    with pytest.raises(CoachError, match="重复形态"):
        prepare_review(request)
    request = request_at(forms=True)
    request.context.history[0].hero_id = "584"
    request.roster[0].id = "584"
    assert "581" in prepare_review(request).options[0].hero_ids


def test_annual_evidence_uses_raw_counts_in_the_right_direction(monkeypatch):
    request = request_at()
    request.context.bp_reference = BPReference(decisionDate="2026-10-02")
    data = Season(games=123, names={h.id: h.name for h in request.roster}, teams={"20": "蓝队", "30": "红队"})
    data.together["101", "102"] = 12
    data.meetings["101", "7"] = 8
    data.versus["101", "7"] = 5
    data.victories["101", "7"] = 3
    data.meetings["7", "101"] = 100
    data.appearances["30", "101", "中路", "选手甲"] = 5
    data.appearances["30", "101", "中路", "选手乙"] = 4
    data.appearances["30", "101", "打野", "选手甲"] = 8
    data.appearances["20", "101", "中路", "选手丙"] = 3
    monkeypatch.setenv("BPMIND_CHOICE", "0")
    monkeypatch.setattr("bpmind.history.advice.season", lambda _: data)
    result = prepare_review(request)
    assert "[2025-10-02, 2026-10-02)" in result.source
    assert "[2025-10-02, 2026-10-02)" in result._position and result.source.startswith(result._position)
    assert len(result._position) < len(result.source)
    assert "_position" not in result.model_dump_json()
    option = next(o for o in result.options if "101" in o.hero_ids)
    briefs = {f.id.split("_")[-1]: f._brief for f in option.facts}
    assert "同队12/" in briefs["duo"]
    assert "对方红队各自出场9/" in briefs["opponent"]
    assert "己方蓝队各自出场3/" in briefs["lineup"]
    assert "同队 12 局" in fact(option, "duo")
    assert "后选对阵英雄7 8 局，英雄101一方 3 胜" in fact(option, "versus")
    assert option._matchup == ("中路", "英雄7")
    assert "_matchup" not in option.model_dump_json()
    assert "对方红队参考期记录，英雄101走中路 9 局" in fact(option, "opponent")
    assert "己方蓝队参考期记录，英雄101走中路 3 局" in fact(option, "lineup")
    assert "英雄102走游走 0 局" in fact(option, "lineup")


@pytest.mark.parametrize("scope", [
    {"start": "2026-09-24"}, {"before": "2026-10-01"},
    {"leagueId": "20260003"}, {"leagueId": "20260003", "matchIds": ["12"]},
])
def test_time_limited_evidence_has_no_annual_lookup(monkeypatch, scope):
    request = request_at()
    ref = BPReference(decisionDate="2026-10-02", **scope)
    request.context.bp_reference = ref
    assert not ref.uses_season and not ref.live
    monkeypatch.setenv("BPMIND_CHOICE", "0")
    monkeypatch.setattr("bpmind.history.advice.season", lambda _: pytest.fail("越界读取"))
    result = prepare_review(request)
    assert f"[{ref.since}, {ref.cutoff})" in result.source
    assert all(not f.id.endswith(("_duo", "_versus")) for o in result.options for f in o.facts)


def test_difference_uses_selected_hero_identity_and_preserves_unknowns():
    from bpmind.draft.pair_review import compare_choices

    request = request_at()
    names = {h.id: h.name for h in request.roster}
    left, right = prepare_review(request).options
    comparison = compare_choices(left, right, names)
    assert "英雄101" in comparison and "英雄103" in comparison
    assert "都争抢" not in comparison
    assert "红方末选合法英雄均为 2 名" in comparison
    assert "主分路可补位均为 1 名" in comparison

    request.context.history[5].lanes = []
    left, right = prepare_review(request).options
    unknown = compare_choices(left, right, names)
    assert "争抢点未知" in unknown and "主分路可补位未知" in unknown
    assert "均无" not in unknown and "合法英雄均为 2 名" in unknown


def test_same_contest_after_role_swap_compares_sets_not_counts_or_order():
    from bpmind.draft.pair_review import compare_choices

    request = request_at()
    names = {h.id: h.name for h in request.roster}
    left, right = prepare_review(request).options
    left._contest_lanes = right._contest_lanes = frozenset({"游走"})
    right._last_fits = 0
    text = compare_choices(left, right, names)
    assert "两组都争抢英雄102" in text and "0 名（对手分析）" in text
    left._contest_lanes = right._contest_lanes = frozenset()
    assert "两组均无争抢点" in compare_choices(left, right, names)
