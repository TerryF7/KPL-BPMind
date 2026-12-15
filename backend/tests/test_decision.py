"""合成局面验证硬约束、全年证据的优先级和时间边界。"""

import asyncio
from datetime import date, timedelta

import pytest

from bpmind.draft.decision import decision
from bpmind.history.advice import Season, weight
from bpmind.history.lanes import with_match_lanes
from bpmind.model.prompts import model_snapshot
from bpmind.model.round import RoundChoice, selected_plan
from bpmind.schemas import Context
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
    for module in ("history.advice", "draft.decision", "services.team_pool"):
        monkeypatch.setattr(f"bpmind.{module}.season", lambda cutoff: data)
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
    assert "测试队" in plan.options[0].reason and "5 局 5 胜" in plan.options[0].reason
    snapshot = asyncio.run(model_snapshot(ctx, plan=plan))
    evidence = snapshot["choiceEvidence"]
    assert evidence["games"] == 18 and evidence["halfLifeDays"] == 90 and evidence["turns"] == [6, 7]
    assert evidence["rows"][0]["weightedAvailable"] == 8
    assert "redTeamId" not in snapshot and "bpReference" not in snapshot
    assert [h["id"] for h in snapshot["legalHeroes"]] == plan.shortlist
    assert "未使用职业选择偏好" in decision(ctx, False).source
