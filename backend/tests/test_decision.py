"""合成局面验证硬约束、全年证据的优先级和时间边界。"""

import asyncio
from datetime import date, timedelta

import pytest

from bpmind.draft.decision import decision
from bpmind.draft.lanes import fitting_choices, recommendation_gaps, side_gaps
from bpmind.history.advice import Season, annual_choice, weight
from bpmind.history.lanes import with_match_lanes
from bpmind.model.prompts import DRAFT_GUIDANCE, model_snapshot, phase_guidance
from bpmind.model.round import RoundChoice, selected_plan
from bpmind.schemas import BPReference, Context
from bpmind.services.team_pool import team_pool
from kpl_core.rules import TURNS


def board(turn=6):
    camp, kind = TURNS[turn-1]
    history = [
        dict(side="blue" if c == 1 else "red", kind=k, heroId=str(i), hero=f"已选{i}", lanes=["打野"])
        for i, (c, k) in enumerate(TURNS[:turn-1], 1)
    ]
    return Context(game=1, turn=turn, side="blue" if camp == 1 else "red", team="A" if camp == 1 else "B",
                   kind=kind, phase="合成", history=history, bestOf=5, globalBP=True, gameVersion="合成",
                   legalHeroes=[dict(id=h, name=h, roles=["辅助"], lanes=lanes) for h, lanes in [
                       ("101", ["中路"]), ("102", ["游走"]), ("103", []), ("104", ["打野"]),
                       ("581", ["中路"]), ("582", ["游走"]),
                   ]])


def test_requires_one_valid_assignment_and_rejects_mixed_pairs():
    ctx = board()
    plan = decision(ctx)
    assert len(plan.options) == 3 and "103" not in plan.shortlist
    assert all(len(set(opt.lanes)) == 2 for opt in plan.options)
    assert all(set(opt.hero_ids) != {"581", "582"} for opt in plan.options)
    for ids, lanes in [(["101"], ["中路"]), (["101", "101"], ["中路", "中路"]),
                       (["101", "102"], ["游走", "中路"]), (["102", "582"], ["游走", "游走"]),
                       (["581", "582"], ["中路", "游走"]), (["104", "582"], ["打野", "游走"])]:
        with pytest.raises(ValueError):
            selected_plan(plan, RoundChoice(heroIds=ids, lanes=lanes, reason="理由", risk="风险", response="应对"))
    plan.options.clear()
    assert len(decision(ctx).options) == 3
    ctx.legal_heroes = ctx.legal_heroes[-2:]
    assert not decision(ctx).options
    ctx = board(7)
    ctx.history[-1].lanes = []
    assert not decision(ctx).shortlist
    ctx.history[-1].lanes = ["中路"]
    assert not {"101", "581", "103"}.intersection(decision(ctx).shortlist)


def test_ban_uses_enemy_gaps_and_not_own_gaps():
    ctx = board(11)
    for idx, lane in enumerate(["中路", "打野", "游走", "对抗路", "发育路", "发育路"], 4):
        ctx.history[idx].lanes = [lane]
    assert decision(ctx).shortlist == ["102", "104", "582"]


def test_manual_pair_uses_partner_order_on_ties_and_highest_joint_support_otherwise():
    ctx = board()
    ctx.legal_heroes = ctx.legal_heroes[:2]
    for hero in ctx.legal_heroes:
        hero.lanes = ["中路", "游走"]
    counts = {"101": {"中路": 10, "游走": 10}, "102": {"中路": 10, "游走": 10}}
    ctx._lane_sample = dict(league="2026", name="合成双选", games=30, counts=counts)
    gaps = side_gaps(ctx, "red")

    def assignment(anchor=None):
        pair, = fitting_choices(ctx, gaps, anchor=anchor)
        return [(hero.id, lane) for hero, lane in pair]

    assert assignment() == [("101", "游走"), ("102", "中路")]
    assert assignment(ctx.legal_heroes[1]) == [("102", "游走"), ("101", "中路")]
    counts["101"]["游走"] = 1
    assert assignment() == [("101", "中路"), ("102", "游走")]
    assert not decision(ctx).options  # 自动推荐仍只看两人相同的主分路。


def test_paired_ranking_combines_existing_allies_new_pair_and_directed_opponents(monkeypatch):
    ctx = board(8)
    ctx.history[6].lanes = ["发育路"]
    ctx.legal_heroes[3].lanes = ["对抗路"]
    ctx = Context.model_validate({**ctx.model_dump(by_alias=True), "phase": "合成双选关系",
                                  "bpReference": {"decisionDate": "2026-10-02"}})
    data = Season(games=100, mass=100)
    monkeypatch.setattr("bpmind.history.advice.season", lambda _: data)
    data.allies["5", "581"] = data.together["5", "581"] = 10
    data.allies["102", "581"] = data.together["102", "581"] = 20
    data.versus["102", "7"] = data.wins["102", "7"] = 12
    data.meetings["102", "7"] = data.victories["102", "7"] = 12
    plan = decision(ctx, False)
    assert [o.hero_ids for o in plan.options] == [["102", "581"], ["104", "581"], ["101", "102"]]
    assert "102与581同队 20 局" in plan.options[0].evidence
    assert "102后选对阵已选7 12 局 12 胜" in plan.options[0].evidence
    assert "已选5与581同队 10 局" in plan.options[1].evidence
    assert "后选对阵" not in plan.options[1].evidence
    alternate = plan.options[1]
    selected = selected_plan(plan, RoundChoice(heroIds=alternate.hero_ids, lanes=alternate.lanes,
                                             reason="两路一起补，方便接应", risk="风险", response="应对"))
    lines = selected.render().splitlines()
    assert lines[:3] == [alternate.title, "战术推断 · 两路一起补，方便接应", "事实依据 · " + alternate.evidence]
    assert "同队 20 局" not in selected.render()


def test_weighted_season_and_team_pool(monkeypatch):
    before = date(2026, 12, 15)
    assert [weight(before - timedelta(days=d), before) for d in (0, 90, 180)] == [1, .5, .25]
    data = Season(names={"101": "101", "102": "102", "104": "104"}, teams={"999": "测试队"},
                  games=20, mass=15, known=18)
    data.mastery["999"]["102", "游走", "合成甲"] = 4
    data.appearances["999", "102", "游走", "合成甲"] = 8
    data.windows[6] = 10
    data.blocked[6, "101"] = 2
    data.chosen[6, "101"] = 7
    data.chosen[6, "102"] = 3
    data.chosen[6, "104"] = 1
    data.allies["102", "104"] = 10
    data.together["102", "104"] = 10
    data.versus["102", "5"] = data.wins["102", "5"] = 4
    data.meetings["102", "5"] = data.victories["102", "5"] = 5
    monkeypatch.setattr("bpmind.history.advice.season", lambda _: data)
    sample = dict(league="2026", name="合成年度", games=20, counts={
        "5": {"打野": 8}, "101": {"中路": 9, "游走": 1}, "102": {"游走": 8}, "104": {"打野": 6}})
    monkeypatch.setattr("bpmind.history.lanes.current_lanes", lambda _: sample)
    ctx = board()
    ctx = Context.model_validate({**ctx.model_dump(by_alias=True), "redTeamId": "999",
                                  "bpReference": {"decisionDate": before.isoformat()}})
    ctx = asyncio.run(with_match_lanes(ctx))
    assert "测试队" in team_pool(ctx, "我方选手合成甲的英雄池")
    assert "选择对应战队" in team_pool(ctx, "对方英雄池")
    assert "未匹配" in team_pool(ctx, "红方选手乙英雄池")
    plan = decision(ctx)
    assert plan.options[0].hero_ids == ["101", "102"] and plan.options[0].lanes == ["中路", "游走"]
    assert "测试队" in plan.options[0].evidence and "5 局 5 胜" in plan.options[0].evidence
    snapshot = asyncio.run(model_snapshot(ctx, plan=plan))
    evidence = snapshot["choiceEvidence"]
    assert evidence["games"] == 18 and evidence["halfLifeDays"] == 90 and evidence["turns"] == [6, 7]
    assert evidence["rows"][0]["weightedAvailable"] == 8
    assert "redTeamId" not in snapshot and "bpReference" not in snapshot
    assert [h["id"] for h in snapshot["legalHeroes"]] == plan.shortlist
    assert "未使用职业选择偏好" in decision(ctx, False).source


def test_frozen_season_does_not_expand_recent_queries_or_open_live_tools():
    ref = BPReference(decisionDate="2026-10-02")
    assert ref.uses_season and not ref.live
    assert ref.preference_start == date(2026, 1, 1)
    assert ref.since == date(2026, 8, 3)


def test_window_preferences_filter_each_pool_before_limiting_and_isolate_results():
    data = Season(names={"101": "101", "102": "102", "104": "旧名称"}, known=20)
    data.windows[6] = 20
    data.chosen[6, "104"] = 8
    data.chosen[6, "101"] = 6
    data.chosen[6, "102"] = 2
    ctx = board(6)
    ctx.bp_reference = BPReference(decisionDate="2026-10-02")
    first = annual_choice(ctx, data, 1)
    assert [row["heroId"] for row in first["rows"]] == ["101"]
    first["rows"][0]["weightedChosen"] = 99

    # 连选第二手仍属同轮，已锁定的英雄须从候选移除。
    following = board(7)
    following.bp_reference = ctx.bp_reference
    following.history[-1].hero_id = following.history[-1].hero = "101"
    following.history[-1].lanes = ["中路"]
    following.legal_heroes = [hero for hero in ctx.legal_heroes if hero.id != "101"]
    assert [row["heroId"] for row in annual_choice(following, data, 1)["rows"]] == ["102"]
    assert [row["weightedChosen"] for row in annual_choice(ctx, data, None)["rows"]] == [6, 2]

    first_ban = board(1)
    first_ban.bp_reference = ctx.bp_reference
    ban = annual_choice(first_ban, data, 1)
    assert ban["rows"][0]["weightedChosen"] == 0
    assert "nextPickAvailable" in ban["rows"][0]

    other = Season(names=data.names, known=10)
    other.windows[6] = 10
    other.chosen[6, "102"] = 5
    assert annual_choice(ctx, other, 1)["rows"][0]["heroId"] == "102"


def second_ban(turn=11):
    ctx = board(turn)
    # 蓝方已锁中、对抗、发育。红方已锁打野、游走、发育。
    for action, lane in zip(ctx.history[4:], ["中路", "打野", "游走", "对抗路", "发育路", "发育路"]):
        action.lanes = [lane]
    return ctx


def test_second_ban_only_targets_primary_lane_even_with_secondary_records():
    ctx = second_ban()
    ctx.history[4].lanes = ["中路", "打野"]
    ctx.legal_heroes[0].lanes = ["中路", "游走"]
    ctx._lane_sample = {"counts": {"5": {"中路": 99, "打野": 1}, "101": {"中路": 99, "游走": 1}},
                        "name": "合成", "games": 100, "league": "2026"}
    plan = decision(ctx)
    assert len(plan.ban_target_gaps) == 1 and set(plan.ban_target_gaps[0]) == {"打野", "游走"}
    assert plan.shortlist == ["102", "104", "582"]
    assert "对方按常用分路尚缺" in plan.render()
    # 即使次分路出场很多，也不能把已选中路改成打野，或把另一名中路当游走禁用。
    ctx.lane_sample["counts"]["101"] = {"中路": 51, "游走": 49}
    ctx.lane_sample["counts"]["5"] = {"中路": 50, "打野": 50}
    assert decision(ctx).ban_target_gaps == plan.ban_target_gaps
    assert decision(ctx).shortlist == plan.shortlist
    assert decision(second_ban(12)).shortlist == ["101", "581"]


def test_current_picks_use_one_lane_without_restricting_manual_lookups():
    ctx = board(7)
    ctx.history[4].lanes = ["游走", "中路"]
    ctx.history[5].lanes = ["中路", "游走"]
    ctx.legal_heroes[0].lanes = ["中路", "打野"]
    ctx.legal_heroes[1].lanes = ["游走", "打野"]
    counts = {a.hero_id: dict.fromkeys(a.lanes, 10) for a in ctx.history}
    counts.update({h.id: dict.fromkeys(h.lanes, 10) for h in ctx.legal_heroes})
    ctx._lane_sample = dict(league="2026", name="合成", games=100, counts=counts)
    plan = decision(ctx)
    assert plan.shortlist == ["102", "104", "582"]
    assert plan.contested_ids == ["104"]
    snapshot = asyncio.run(model_snapshot(ctx, plan=plan))
    assert len(snapshot["laneGaps"]["red"]) == 1
    assert "中路" not in snapshot["laneGaps"]["red"][0]
    assert any(group[0][0].id == "101" for group in fitting_choices(ctx, side_gaps(ctx, "red")))


def test_confirmed_primary_conflict_is_resolved_before_looking_at_candidates():
    ctx = second_ban()
    ctx.history[4].lanes = ["中路", "打野"]
    ctx.history[7].lanes = ["中路", "对抗路"]
    ctx._lane_sample = dict(league="2026", name="合成", games=100,
                            counts={"5": {"中路": 99, "打野": 1}, "8": {"中路": 60, "对抗路": 40}})
    gaps = recommendation_gaps(ctx, "blue")
    assert len(gaps) == 1 and set(gaps[0]) == {"打野", "游走"}
    ctx.legal_heroes = ctx.legal_heroes[:1]
    assert not decision(ctx).options


def test_all_phases_and_local_explanations_stay_on_requested_tactics():
    excluded = ("摇摆", "换路", "暴露", "资源分配", "资源需求", "经济分配", "经济来源")
    for turn in range(1, 21):
        ctx = board(turn)
        for side in ("blue", "red"):
            lanes = iter(["发育路", "对抗路", "打野", "中路", "游走"])
            for action in ctx.history:
                if action.kind == "pick" and action.side == side:
                    action.lanes = [next(lanes)]
        plan = decision(ctx)
        assert plan.options
        text = DRAFT_GUIDANCE + phase_guidance(ctx) + plan.model_dump_json()
        assert not any(word in text for word in excluded)


def test_second_ban_protects_own_and_splits_enemy_only_in_candidate_lane(monkeypatch):
    ctx = second_ban()
    ctx = Context.model_validate({**ctx.model_dump(by_alias=True), "phase": "合成二轮方向",
                                  "bpReference": {"decisionDate": "2026-10-02"}})
    data = Season(games=100, mass=100)
    monkeypatch.setattr("bpmind.history.advice.season", lambda _: data)
    data.picks.update({"5": 20, "6": 25})
    for name, lane, count in [("104", "打野", 10), ("102", "中路", 30), ("582", "游走", 4)]:
        stats = data.by_lane[name, lane]
        stats.picks = count
        stats.together["5"] = stats.allies["5"] = count
        stats.meetings["6"] = stats.versus["6"] = count
        stats.victories["6"] = stats.wins["6"] = count - 1
    # 反向交手、己方搭档都不能作为本次禁用证据。
    wrong = data.by_lane["102", "游走"]
    wrong.meetings["5"] = wrong.versus["5"] = wrong.wins["5"] = wrong.victories["5"] = 20
    wrong.together["6"] = wrong.allies["6"] = 20
    plan = decision(ctx, False)
    assert plan.shortlist[0] == "104"
    why, facts = plan.render().splitlines()[1:3]
    assert "对方已选5" in why and "保护我方已选6" in why and "同队" not in why
    assert "与对方已选5同队 10 局" in facts and "10 局 9 胜" in facts
    assert all("保护我方" not in o.reason and "拆散" not in o.reason for o in plan.options[1:])


def test_early_heat_and_first_pick_opportunity_use_different_denominators(monkeypatch):
    data = Season(names={"101": "101", "102": "102"}, games=100, known=80, mass=50)
    monkeypatch.setattr("bpmind.history.advice.season", lambda _: data)
    data.windows.update({1: 40, 5: 30})
    for h in data.names:
        data.chosen[1, h] = data.chosen[5, h] = 5
    data.pick_games.update({"101": 10, "102": 50})
    data.ban_games.update({"101": 35, "102": 15})
    data.picks.update({"101": 5, "102": 30})
    data.bans.update({"101": 10, "102": 10})
    ctx = board(1)
    ctx = Context.model_validate({**ctx.model_dump(by_alias=True), "phase": "合成热度",
                                  "bpReference": {"decisionDate": "2026-10-02"}})
    plan = decision(ctx, True)
    assert plan.shortlist[0] == "102"
    why, facts = plan.render().splitlines()[1:3]
    assert "禁掉" in why and "%" not in why and facts.startswith("事实依据 · ")
    assert "BP 率 65.0%，出场 50 局" in plan.render() and "加权 BP 率 80.0%" in plan.render()
    snapshot = asyncio.run(model_snapshot(ctx, plan=plan, include_choice=True))
    evidence = snapshot["choiceEvidence"]
    assert (evidence["seasonGames"], evidence["games"]) == (100, 80)
    row = next(r for r in evidence["rows"] if r["heroId"] == "102")
    assert row["weightedAvailable"] == 40 and row["nextPickAvailable"] == 30
    assert row["weightedPickRate"] == .6 and row["bans"] == 15
    assert "choiceEvidence" not in asyncio.run(model_snapshot(ctx, include_choice=False))


def test_contested_pool_obeys_previous_games_turns_and_future_picks():
    ctx = board(5)
    assert "以抢代禁" in decision(ctx).render()
    ctx.shared_pick_ids = []
    assert not decision(ctx).contested_ids
    ctx.shared_pick_ids = None
    ctx.game = 2
    assert not decision(ctx).contested_ids
    ctx.shared_pick_ids = ["102", "104"]
    plan = decision(ctx)
    assert plan.contested_ids == ["102", "104"]
    assert "以抢代禁" not in plan.options[0].reason
    assert "sharedPickIds" not in asyncio.run(model_snapshot(ctx, plan=plan))
    for invalid in [["102", "102"], ["999"]]:
        with pytest.raises(ValueError):
            Context.model_validate({**ctx.model_dump(by_alias=True), "sharedPickIds": invalid})
    assert "留抢" in decision(board(1)).options[0].risk
    assert not decision(board(2)).contested_ids
    assert not decision(second_ban()).contested_ids  # 对方缺的打野、游走均已被我方锁定
    for turn in [10, 18, 19, 20]:
        ctx = board(turn)
        for side in ["red", "blue"]:
            lanes = iter(["发育路", "对抗路", "打野", "中路", "游走"])
            for a in ctx.history:
                if a.kind == "pick" and a.side == side:
                    a.lanes = [next(lanes)]
        plan = decision(ctx)
        assert plan.options
        if turn in (10, 20):
            assert not plan.contested_ids
        else:
            assert "游走" in plan.options[0].lanes and "蓝方锁阵" in plan.options[0].response
            assert "以抢代禁" in plan.options[0].reason
