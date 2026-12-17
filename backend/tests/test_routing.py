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
    ("罗列本手可禁用的英雄", TurnPolicy("required", (), "none")),
    ("这一轮的 BP 推荐", TurnPolicy("none", (), "none")),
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


def _chat(draft, text, *history):
    return ChatRequest(context=draft, messages=[*history, {"role": "user", "content": text}])


def _prior(hero="525"):
    return [{"role": "user", "content": "2025年夏季赛鲁班大师一抢率是多少", "position": {"game": 1, "turn": 1}},
            {"role": "assistant", "content": "旧数字 7/11",
             "review": {"topic": "hero", "leagueId": "20250002", "hero": hero}}]


@pytest.mark.parametrize("text", [
    "2025 年夏季赛鲁班大师的一抢率是多少，本手还能禁哪些游走？",
    "2025年夏季赛鲁班大师的一抢率是多少？本手还能禁哪些游走？",
    "这手有哪些游走可禁；鲁班大师在2025年夏季赛的首抢率是多少？",
    "2025年夏季赛，鲁班大师的一抢率是多少？现在还有哪些游走可以禁？",
])
def test_mixed_plan_is_independent_of_word_order(draft, text, monkeypatch):
    import asyncio
    from bpmind.schemas import AnalyticsEvidence
    from bpmind.services import coach, planning, telemetry

    def query(call, league, topic, **args):
        assert (league, topic, args["hero"]) == ("2025年夏季赛", "hero", "鲁班大师")
        return AnalyticsEvidence(
            callId=call, league="合成夏季赛", leagueId="20250002", sourceVersion="合成",
            facts=[dict(label="蓝方可一抢时选用鲁班大师", value="2/5（40.0%）", numerator=2, denominator=5)],
            scope=_prior()[1]["review"], notes=[])

    monkeypatch.setattr(planning, "query", query)
    request = _chat(draft, text)
    first, pool = planning.plan_tasks(request)
    assert first.tools == ("get_hero_stats",) and pool.tools == ("list_legal_heroes",)
    with telemetry.tracing() as trace:
        result = asyncio.run(coach.consult(request, lambda: pytest.fail("不需要模型")))
    assert "2/5" in result.reply and "合成形态乙" in result.reply and "合成形态甲" not in result.reply
    assert result.evidence.lane == "游走" and result.analyticsEvidence.scope.hero == "525"
    assert trace.route == "mixed" and trace.status == "ok"
    assert len({s["callId"] for s in trace.steps if s["refs"]}) == 2


@pytest.mark.parametrize(("text", "kind"), [
    ("2025年夏季赛鲁班大师一抢率？本手能选哪些游走？", "clarify"),
    ("2025年夏季赛鲁班大师一抢率？本手能禁哪些游走和中路？", "clarify"),
    ("2025年夏季赛鲁班大师一抢率？本手补位", "fit"),
    ("2025年夏季赛鲁班大师一抢率？双方分路", "lineups"),
    ("2025年夏季赛一共几局？本手能禁哪些游走？", "candidates"),
    ("历史赛事张飞打过什么位置？本手推荐谁？", "draft"),
])
def test_mixed_second_subtask(draft, text, kind):
    from bpmind.services.planning import plan_tasks
    assert plan_tasks(_chat(draft, text))[1].kind == kind


def test_explicit_changes_override_prior_scope(draft):
    from bpmind.services.planning import plan_tasks
    def task(text):
        return plan_tasks(_chat(draft, text, *_prior()))[0]
    assert task("换成钟馗呢？").hero == "钟馗"
    assert task("那上一届呢？").previous and task("那上一届呢？").hero == "525"
    assert task("那上一届夏季赛呢？").anchor == "20250002"
    assert task("2024年夏季赛，张飞一抢率？").league == "2024年夏季赛"
    for text in ("那怎么克制他呢？", "历史上对手常用打野，本手能禁哪些游走？",
                 "鲁班大师的一抢率高，本手还能禁谁？", "2025夏季赛张飞一抢率和胜率是多少？"):
        assert not plan_tasks(_chat(draft, text, *_prior()))


def test_replay_excludes_prior_conversation_and_blocks_reports(draft, monkeypatch):
    import asyncio
    from bpmind.services import coach, planning
    from bpmind.services.conversation import bounded_request, preference_note
    draft["bpReference"] = {"decisionDate": "2026-10-10", "leagueId": "20260004", "matchIds": ["12"]}
    monkeypatch.setattr(planning, "query", lambda *a, **k: pytest.fail("不能读取全届数据"))
    for text in ("2025年夏季赛张飞一抢率？", "2025年夏季赛梓墨英雄池前三与上一届一抢率？"):
        request = _chat(draft, text, *_prior())
        assert len(bounded_request(request).messages) == 1 and not preference_note(request)
        answer = asyncio.run(coach.consult(request, lambda: pytest.fail("不应连接模型")))
        assert "受限回放" in answer.reply and not answer.analyticsEvidence


@pytest.mark.parametrize("label", ["第 1 局 · 第 1 手", "第 2 局 · 第 6–7 手", ""])
def test_history_without_structured_position_is_ignored(draft, label):
    from bpmind.services.conversation import bounded_request, preference_note

    request = _chat(draft, "继续", {"role": "user", "content": f"{label} · 红方选人：我偏好开团"},
                    {"role": "assistant", "content": "收到"})
    bounded = bounded_request(request)
    assert bounded.messages == request.messages[-1:]
    assert "开团" not in preference_note(bounded)


@pytest.mark.parametrize(("game", "turn", "keep"), [(1, 1, True), (1, 2, True), (1, 6, False), (2, 1, False)])
def test_history_position_is_independent_of_display_text(draft, game, turn, keep):
    from bpmind.services.conversation import bounded_request, preference_note

    previous = {"role": "user", "content": "我偏好反打", "position": {"game": game, "turn": turn}}
    bounded = bounded_request(_chat(draft, "继续", previous, {"role": "assistant", "content": "收到"}))
    assert len(bounded.messages) == (3 if keep else 1)
    assert ("明确偏好：反打" in preference_note(bounded)) is keep


def test_only_prior_questions_can_specify_a_position(draft):
    position = {"game": 1, "turn": 1}
    with pytest.raises(ValidationError):
        _chat(draft, "继续", {"role": "assistant", "content": "旧回复", "position": position})
    with pytest.raises(ValidationError):
        ChatRequest(context=draft, messages=[{"role": "user", "content": "继续", "position": position}])


def test_history_budget_and_confirmed_preferences(draft):
    from bpmind.services.conversation import bounded_request, preference_note
    def pair(question, reply, game=1, turn=2):
        return [{"role": "user", "content": question, "position": {"game": game, "turn": turn}},
                {"role": "assistant", "content": reply}]
    confirmed = pair("我偏好开团", "我偏好保护")
    prior = pair("历史上张飞在夏季赛的分路如何？", "旧英雄分路 7/11")
    request = bounded_request(_chat(draft, "本手怎么禁？", *confirmed, *prior))
    assert "7/11" not in str(request.messages) and "明确偏好：开团" in preference_note(request)
    assert "明确偏好：保护" in preference_note(_chat(draft, "偏好改为保护", *confirmed))
    assert "无已确认" in preference_note(_chat(draft, "取消偏好", *confirmed))
    assert "无已确认" in preference_note(_chat(draft, "本手建议", *pair("谁适合", "我偏好保护")))
    assert len(bounded_request(_chat(draft, "继续", *confirmed * 5)).messages) == 7
    for old in (pair("上局", "跨局", game=2), pair("后续", "撤销", turn=3), pair("旧", "长"*3000)):
        assert len(bounded_request(_chat(draft, "继续", *old)).messages) == 1
