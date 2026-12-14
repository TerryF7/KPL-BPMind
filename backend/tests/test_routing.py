"""合成局面独立验证工具权限和进入问答、分析的共同约束。"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from bpmind.schemas import ChatRequest, Context, EventReview, PairReview
from bpmind.services.analysis import AnalysisRequest
from bpmind.services.routing import TurnPolicy, plan_turn


@pytest.fixture
def draft():
    return {
        "game": 1, "turn": 2, "team": "B", "side": "red", "kind": "ban",
        "phase": "合成禁用", "bestOf": 3, "globalBP": True, "gameVersion": "合成",
        "history": [{"side": "blue", "kind": "ban", "heroId": "581", "hero": "合成形态甲"}],
        "legalHeroes": [{"id": "582", "name": "合成形态乙", "lanes": ["游走"], "roles": []}],
    }


@pytest.mark.parametrize(("question", "policy"), [
    ("历史上对手常用打野，本手能禁哪些游走？", TurnPolicy("required", ("游走",), "none")),
    ("本手有中路和游走可以禁吗？", TurnPolicy("none", ("中路", "游走"), "none")),
    ("上一局有哪些游走可以禁？", TurnPolicy("none", ("游走",), "none")),
    ("历史上合成英雄打过什么位置？", TurnPolicy("none", (), "lanes")),
    ("请给本手禁用建议", TurnPolicy("none", (), "none")),
    ("历史上合成英雄与谁搭配走中路？", TurnPolicy("none", ("中路",), "relations")),
])
def test_live_tool_scope(draft, question, policy):
    draft["bpReference"] = {"decisionDate": datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()}
    assert plan_turn(Context.model_validate(draft), question) == policy


def test_replay_does_not_offer_unrestricted_history(draft):
    draft["bpReference"] = {"decisionDate": "2026-09-03", "leagueId": "20260003", "matchIds": ["12"]}
    position = Context.model_validate(draft)
    assert plan_turn(position, "历史赛事中合成英雄走哪条路？").history == "none"
    assert plan_turn(position, "历史赛事中合成英雄有哪些搭配？").history == "relations"


@pytest.mark.parametrize("invalid", ["overlap", "occupied_form", "repeated_action"])
def test_invalid_pool_never_enters_either_path(draft, invalid):
    # 禁用一种形态后，另一形态仍可使用。选用则占用所有形态。
    Context.model_validate(draft)
    if invalid == "overlap":
        draft["legalHeroes"][0]["id"] = "581"
    elif invalid == "occupied_form":
        draft.update(turn=6, kind="pick")
        draft["history"] = [
            dict(side=side, kind="ban", heroId=str(101 + i), hero=f"合成禁用{i}")
            for i, side in enumerate(("blue", "red", "blue", "red"))
        ] + [dict(side="blue", kind="pick", heroId="581", hero="合成形态甲")]
    else:
        draft["history"].append({**draft["history"][0], "side": "red"})
        draft.update(turn=3, side="blue")
    with pytest.raises(ValidationError):
        ChatRequest(context=draft, messages=[{"role": "user", "content": "合成问题"}])
    with pytest.raises(ValidationError):
        AnalysisRequest(context=draft, recommendations=True, winEstimate=False)


@pytest.mark.parametrize("text,prior,league", [
    ("2026 年总对阵盾山时通常怎么应对？", None, "2026年总"),
    ("谁的 BP 率最高？", None, None),
    ("那钟馗呢？", "20260004", "20260004"),
    ("换成 2025 夏季赛呢？", "20260004", "2025夏季赛"),
    ("最近一届梓墨的英雄池", "20250002", None),
    ("20260004 狼队战绩", None, "20260004"),
])
def test_event_review_is_scoped(draft, text, prior, league):
    prior = EventReview(topic="event", leagueId=prior) if prior else None
    policy = plan_turn(Context.model_validate(draft), text, prior)
    assert policy.history == "analytics" and policy.league == league and policy.required
    draft["bpReference"] = {"decisionDate": "2026-10-10", "leagueId": "20260004", "matchIds": ["12"]}
    assert plan_turn(Context.model_validate(draft), text, prior).history != "analytics"


@pytest.mark.parametrize("question", ["那上一届呢？", "那上届呢？", "前一届", "再看上一届夏季赛"])
def test_previous_edition_keeps_only_the_requested_topic(draft, question):
    scope = PairReview(topic="relations", leagueId="20250002", trigger="509", candidate="175", context="enemy", turn=6)
    plan = plan_turn(Context.model_validate(draft), question, scope)
    assert (plan.anchor, plan.relative, plan.repeat, plan.queries) == ("20250002", "previous", scope, ("pairs",))
    changed = plan_turn(Context.model_validate(draft), "那上一届狼队战绩呢？", scope)
    assert changed.repeat is None and "team" in changed.queries
    draft["bpReference"] = {"decisionDate": "2026-10-10", "leagueId": "20260004", "matchIds": ["12"]}
    assert plan_turn(Context.model_validate(draft), question, scope).history != "analytics"
