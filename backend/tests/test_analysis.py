"""使用模拟服务商验证本手推荐、阵容估计及盲选隔离。"""

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import AsyncOpenAI

from bpmind.api import app
from bpmind.model import connection, store as model_store


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(model_store, "SETTINGS_FILE", tmp_path / "private" / "model.json")
    model_store.save(connection.ModelConnection("openai", "analysis-fixture", "synthetic-test-key"))
    with TestClient(app, base_url="http://localhost") as session:
        yield session


def position(hand=6, candidates=6):
    rounds = [("ban", "brbr"), ("pick", "brrbbr"), ("ban", "rbrbrb"), ("pick", "rbbr")]
    order = [(kind, "blue" if team == "b" else "red") for kind, sides in rounds for team in sides]
    history = [{"heroId": str(i + 100), "hero": f"合成英雄{i}", "side": side, "kind": kind}
               for i, (kind, side) in enumerate(order[:hand - 1])]
    for action in history:
        if action["kind"] == "pick":
            action["lanes"] = ["对抗路", "游走", "发育路"]
    context = {"game": 1, "turn": hand, "history": history, "bestOf": 3, "globalBP": True,
               "gameVersion": "合成版本", "legalHeroes": []}
    if hand <= len(order):
        kind, side = order[hand - 1]
        context.update(kind=kind, side=side, team="A" if side == "blue" else "B", phase="合成阶段",
                       legalHeroes=[{"id": str(200 + i), "name": f"合成候选{i}", "roles": ["法师"],
                                     "lanes": ["中路" if i % 2 == 0 else "打野"]} for i in range(candidates)])
    return context


def suggest(count):
    return [{"heroId": str(200 + i), "reason": f"阵容理由{i}"} for i in range(count)]


@pytest.mark.parametrize(("hand", "step", "field"), [
    (1, 1, "side"), (1, 1, "kind"), (6, 5, "kind"), (7, 6, "side"),
    (20, 20, "side"), (21, 1, "kind"), (21, 20, "side"),
])
def test_invalid_draft_order_is_rejected_at_the_boundary(client, hand, step, field):
    context = position(hand)
    action = context if step == hand else context["history"][step - 1]
    action[field] = {"red": "blue", "blue": "red", "pick": "ban", "ban": "pick"}[action[field]]
    assert post(client, context, recommendations=hand != 21).status_code == 422
    if hand != 21:
        for query in ({"check": "lineups"}, {"messages": [{"role": "user", "content": "合成提问"}]}):
            assert client.post("/api/ai/chat", json={"context": context, **query}).status_code == 422


def mock_response(monkeypatch, payload):
    captured = []

    def endpoint(request):
        captured.append(json.loads(request.content))
        assert request.url.path == "/v1/responses"
        return httpx.Response(200, json=payload)

    monkeypatch.setattr("openai.AsyncOpenAI", lambda **kwargs: AsyncOpenAI(
        **kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(endpoint)),
    ))
    return captured


def mock_provider(monkeypatch, result, status="completed", *, refusal=False):
    content = [{"type": "output_text", "text": json.dumps(result), "annotations": []}]
    if refusal:
        content.append({"type": "refusal", "refusal": "private-refusal"})
    return mock_response(monkeypatch, {
        "object": "response", "status": status, "id": "analysis-fixture",
        "output": [{"id": "msg_analysis", "type": "message", "role": "assistant", "content": content}],
    })


def post(client, context, recommendations=True, estimate=True, headers=None):
    return client.post("/api/ai/analysis", headers=headers, json={
        "context": context, "recommendations": recommendations, "winEstimate": estimate,
    })


def test_chat_and_analysis_release_separate_clients_on_failure(client, monkeypatch):
    sessions, budgets = [], []

    def unavailable(request):
        budgets.append(json.loads(request.content)["max_output_tokens"])
        return httpx.Response(429, json={"error": {"message": "synthetic"}})

    def provider(**kwargs):
        session = httpx.AsyncClient(transport=httpx.MockTransport(unavailable))
        sessions.append(session)
        return AsyncOpenAI(**kwargs, http_client=session)

    monkeypatch.setattr("openai.AsyncOpenAI", provider)
    context = position()
    response = client.post("/api/ai/chat", json={
        "context": context, "messages": [{"role": "user", "content": "请给本手建议"}],
    })
    assert response.status_code == 502
    assert post(client, context).status_code == 502
    assert budgets == [2000, 2000]
    assert len(sessions) == 2 and all(session.is_closed for session in sessions)


@pytest.mark.parametrize(("hand", "pool", "recommend", "estimate", "count", "forecast"), [
    (1, 6, True, True, 5, False), (5, 2, True, True, 2, False), (6, 5, True, True, 2, True),
    (6, 4, True, False, 2, False), (6, 0, False, True, 0, True), (21, 0, True, True, 0, True),
])
def test_outputs_are_legal_and_relative_to_confirmed_lineups(
        client, monkeypatch, hand, pool, recommend, estimate, count, forecast):
    choices = suggest(count)
    reply = {"recommendations": choices}
    expected = [dict(heroId=row["heroId"], reason="战术推断 · " + row["reason"]) for row in choices]
    if hand == 6 and count:
        reply = dict(heroIds=["200", "201"], lanes=["中路", "打野"], reason="中野联动", risk="可能被拆", response="补保护")
        expected = [dict(heroId=h, reason=lane + " · 战术推断 · 中野联动")
                    for h, lane in zip(reply["heroIds"], reply["lanes"])]
    captured = mock_provider(monkeypatch, reply)
    context = position(hand, pool)
    result = post(client, context, recommend, estimate)
    assert result.status_code == 200 and len(captured) == int(bool(count))
    assert result.json()["recommendations"] == expected
    win = result.json()["winEstimate"]
    if forecast:
        assert 0 < win["blue"] < 100 and win["blue"] + win["red"] == 100
        assert "历史普通局" in win["reason"]
    else:
        assert win is None
    if not count:
        return
    assert "winEstimate" not in captured[0]["text"]["format"]["schema"]["properties"]
    instructions, snapshot = captured[0]["input"]
    assert instructions["role"] == "system" and snapshot["role"] == "user"
    assert "近期加权 BP 率" in instructions["content"]
    assert "为什么现在选或禁" in instructions["content"]
    assert {1: "首轮禁用", 5: "蓝方一抢", 6: "同轮双选"}[hand] in instructions["content"]
    payload = json.loads(snapshot["content"])
    assert payload["context"]["history"] == context["history"]
    assert ("legalHeroes" in payload["context"]) == bool(count)
    assert payload["recommendations"] and "winEstimate" not in payload
    assert captured[0]["store"] is False and captured[0]["text"]["format"]["strict"] is True


def test_second_ban_uses_same_filtered_options_in_chat_and_analysis(client, monkeypatch):
    context = position(11, 3)
    context["phase"] = "伪造的第一轮选择"
    context["legalHeroes"][1]["lanes"] = ["发育路"]
    context.update(game=2, sharedPickIds=["200"])
    captured = mock_provider(monkeypatch, {"recommendations": [suggest(3)[i] for i in [0, 2]]})
    result = post(client, context, estimate=False)
    assert result.status_code == 200
    plan = result.json()["decision"]
    assert plan["shortlist"] == ["200", "202"] and plan["contestedIds"] == ["200"]
    assert len(plan["banTargetGaps"]) == 1 and set(plan["banTargetGaps"][0]) == {"中路", "打野"}
    instructions, snapshot = captured[0]["input"]
    assert "第二轮禁用" in instructions["content"] and "保护我方已选" in instructions["content"]
    assert "拆对方搭档" in instructions["content"] and "已占分路" in instructions["content"]
    assert json.loads(snapshot["content"])["context"]["decision"] == plan
    captured = mock_provider(monkeypatch, dict(heroIds=["200"], lanes=["中路"], reason="合成", risk="风险", response="应对"))
    result = client.post("/api/ai/chat", json={
        "context": context, "messages": [{"role": "user", "content": "按 BP 率看，这轮该拆对方哪个搭档？"}],
    })
    assert result.status_code == 200 and "合成候选0" in result.json()["reply"]
    instructions, snapshot, _ = captured[0]["input"]
    assert "第二轮禁用" in instructions["content"] and "sharedPickIds" not in snapshot["content"]
    assert json.loads(snapshot["content"])["decision"] == plan


def test_last_pick_keeps_alternative_lanes_and_detects_conflicts_without_changing_legality(client, monkeypatch):
    context = position(20)
    # 蓝方标签合计覆盖五路，但两名英雄只能走中路。红方最后一选仍可中游摇摆。
    lanes = {
        "blue": iter([["中路"], ["中路"], ["打野", "游走"], ["对抗路"], ["发育路"]]),
        "red": iter([["中路", "游走"], ["打野"], ["对抗路"], ["发育路"]]),
    }
    for action in context["history"]:
        if action["kind"] == "pick":
            action["lanes"] = next(lanes[action["side"]])
    candidates = suggest(6)[::2]
    captured = mock_provider(monkeypatch, {"recommendations": candidates})
    assert post(client, context, estimate=False).status_code == 200
    snapshot = json.loads(captured[0]["input"][1]["content"])["context"]
    assert snapshot["laneGaps"]["blue"] == "分路冲突"
    assert sorted(snapshot["laneGaps"]["red"]) == [["中路"], ["游走"]]
    assert snapshot["legalHeroes"] == context["legalHeroes"][::2]


@pytest.mark.parametrize("hand", [6, 7, 9, 19, 20, 21])
def test_local_forecast_never_uses_credentials_or_provider(client, monkeypatch, hand):
    from bpmind.services import analysis

    monkeypatch.setattr(model_store, "current", lambda *_: pytest.fail("不读取模型连接"))
    monkeypatch.setattr(analysis, "prepare_model", lambda: pytest.fail("不调用 LLM"))
    context = position(hand, 0)
    result = post(client, context, recommendations=False)
    assert result.status_code == 200
    assert post(client, context, recommendations=False).json() == result.json()
    reason = result.json()["winEstimate"]["reason"]
    assert ("已锁阵" if hand == 21 else "末手枚举" if hand == 20 else "模拟后续禁选") in reason
    assert post(client, context, False, headers={"Authorization": "Bearer synthetic"}).status_code == 422


@pytest.mark.parametrize(("hand", "locked"), [(7, "105"), (11, None)])
def test_relation_scope_stays_local_and_a_ban_is_never_a_double_pick(client, monkeypatch, hand, locked):
    from bpmind.tools import bp_relations

    context = position(hand)
    context["bpReference"] = {"decisionDate": "2026-09-05", "leagueId": "20260003",
                              "matchIds": ["98765"], "before": "2026-09-03"}
    queries = []

    def query(**kwargs):
        queries.append(kwargs)
        return {"rows": [], "heroes": {}, "games": 3}

    monkeypatch.setattr(bp_relations, "query_turn_relations", query)
    captured = mock_provider(monkeypatch, {"recommendations": suggest(5)})
    assert post(client, context, estimate=False).status_code == 200
    request, = queries
    assert request["locked"] == locked and request["match_ids"] == ("98765",)
    assert request["before"].isoformat() == "2026-09-03"
    snapshot = json.loads(captured[0]["input"][1]["content"])["context"]
    assert snapshot["bpEvidence"]["games"] == 3 and "bpReference" not in snapshot

    # The live forecast must not silently use newer data for a historical replay.
    assert post(client, context, recommendations=False).status_code == 422
    assert len(queries) == len(captured) == 1


@pytest.mark.parametrize("scope", [
    {"decisionDate": "2026-02-30"}, {"decisionDate": "9999-01-01"},
    {"decisionDate": "2026-10-06", "before": "2026-10-07"},
    {"decisionDate": "2026-10-06", "start": "2025-10-05"},
    {"decisionDate": "2026-10-06", "matchIds": ["123"]},
])
def test_invalid_reference_never_reaches_provider(client, monkeypatch, scope):
    captured = mock_provider(monkeypatch, None)
    assert post(client, {**position(), "bpReference": scope}).status_code == 422
    assert not captured


@pytest.mark.parametrize("bad", [
    {"recommendations": suggest(2)},
    {"recommendations": suggest(6)},
    {"recommendations": [*suggest(2), suggest(1)[0]]},
    {"recommendations": [*suggest(2), {"heroId": "999", "reason": "池外"}]},
    {"recommendations": suggest(3), "winEstimate": {"blue": 51, "reason": "未启用"}},
])
def test_reject_invalid_choices_or_unrequested_estimate(client, monkeypatch, bad):
    mock_provider(monkeypatch, bad)
    assert post(client, position(5), estimate=False).status_code == 502


def test_local_failure_does_not_fall_back_to_provider(client, monkeypatch):
    from analytics.models import live

    def unavailable(_):
        raise RuntimeError("synthetic internal error")

    monkeypatch.setattr(live, "model_for", unavailable)
    captured = mock_provider(monkeypatch, None)
    response = post(client, position(), recommendations=False)
    assert response.status_code == 503 and "synthetic" not in response.text
    assert not captured


def test_reject_incomplete_structured_response(client, monkeypatch):
    mock_provider(monkeypatch, {"recommendations": suggest(3)}, status="incomplete")
    response = post(client, position(), estimate=False)
    assert response.status_code == 502 and "未完成" in response.json()["detail"]


@pytest.mark.parametrize("hand", [5, 6])
@pytest.mark.parametrize("output", [
    {}, {"output": None},
    {"output": [{"type": "message", "role": "assistant"}]},
    {"output": [{"type": "message", "role": "assistant", "content": None}]},
])
def test_malformed_provider_response_is_rejected_once(client, monkeypatch, hand, output):
    calls = mock_response(monkeypatch, {"object": "response", "status": "completed", "id": "private-id", **output})
    result = post(client, position(hand, 2), estimate=False)
    assert result.status_code == 502 and len(calls) == 1
    assert "private-id" not in result.text and "recommendations" not in result.json()


def test_skip_empty_requests_and_protect_blind_decider(client, monkeypatch):
    captured = mock_provider(monkeypatch, None)
    assert post(client, position(1), recommendations=False).json() == {"recommendations": [], "winEstimate": None}
    assert post(client, position(21), estimate=False).json() == {"recommendations": [], "winEstimate": None}
    assert post(client, position(), False, False).status_code == 422
    blind = {**position(), "game": 7, "bestOf": 7}
    assert post(client, blind).status_code == 422
    chat = client.post("/api/ai/chat", json={"context": blind, "messages": [{"role": "user", "content": "合成问题"}]})
    assert chat.status_code == 422
    assert post(client, position(), headers={"x-bpmind-connection": "other-tab"}).status_code == 409
    assert post(client, position(), headers={"Origin": "https://elsewhere.example"}).status_code == 403
    assert not captured


@pytest.mark.parametrize("game, global_bp, expected", [(7, True, 200), (8, True, 200),
                                                      (9, True, 422), (9, False, 422)])
def test_bo9_allows_public_games_and_protects_the_blind_decider(client, monkeypatch, game, global_bp, expected):
    captured = mock_provider(monkeypatch, None)
    for hand in (1, 21):
        context = {**position(hand), "game": game, "bestOf": 9, "globalBP": global_bp}
        response = post(client, context, recommendations=hand == 21, estimate=hand == 1)
        assert response.status_code == expected
    assert not captured


def test_experimental_preferences_do_not_enter_forecast(client, monkeypatch):
    from bpmind.model import prompts

    context = position(7)
    context["bpReference"] = {"decisionDate": "2026-10-10", "leagueId": "20260004"}
    monkeypatch.setenv("BPMIND_CHOICE", "1")
    monkeypatch.setattr(prompts, "preference", lambda _: {"rows": [{"heroId": "200"}]})
    monkeypatch.setattr(prompts, "current_relations", lambda _: None)
    captured = mock_provider(monkeypatch, {"recommendations": suggest(5)})
    assert post(client, context, estimate=False).status_code == 200
    assert "choiceEvidence" in captured[0]["input"][1]["content"]
    context.pop("bpReference")
    captured = mock_provider(monkeypatch, {"recommendations": suggest(5)})
    response = client.post("/api/ai/analysis", json={
        "context": context, "recommendations": True, "winEstimate": True,
        "matchup": {"blueTeamId": "10020", "redTeamId": "10027"},
    })
    assert response.status_code == 200
    assert "计入双方战队实力" in response.json()["winEstimate"]["reason"]
    assert "matchup" not in captured[0]["input"][1]["content"]
    assert "winEstimate" not in captured[0]["input"][1]["content"]


@pytest.mark.parametrize("matchup", [
    {"blueTeamId": "10020", "redTeamId": "10020"},
    {"blueSpent": ["104", "110", "111", "112", "113"]},
    {"redSpent": ["581", "582", "111", "112", "113"]},
    {"redSpent": ["110"]},
])
def test_forecast_rejects_conflicting_teams_and_spent_heroes(client, matchup):
    matchup = {"blueSpent": ["120", "121", "122", "123", "124"],
               "redSpent": ["130", "131", "132", "133", "134"], **matchup}
    response = client.post("/api/ai/analysis", json={
        "context": {**position(), "game": 2}, "recommendations": False, "winEstimate": True,
        "matchup": matchup,
    })
    assert response.status_code == 422


def test_live_recommendations_exclude_unseen_from_pins(client, monkeypatch):
    sample = dict(league="20260004", name="合成赛事", games=10, counts={"201": {"发育路": 4}, "203": {"中路": 1}})
    monkeypatch.setattr("bpmind.history.lanes.current_lanes", lambda _: sample)
    choices = suggest(4)[1::2]
    captured = mock_provider(monkeypatch, {"recommendations": choices[::-1]})
    context = position(1, 4)
    context["bpReference"] = {"decisionDate": "2026-12-15"}
    response = post(client, context, estimate=False)
    assert response.status_code == 200
    rows = response.json()["recommendations"]
    assert [h["heroId"] for h in rows] == ["201", "203"]
    assert [r["reason"] for r in rows] == [
        "战术推断 · 阵容理由1\n事实依据 · 合成候选1主分路发育路 4 局。",
        "战术推断 · 阵容理由3\n事实依据 · 合成候选3主分路中路 1 局。",
    ]
    prompt = json.loads(captured[0]["input"][1]["content"])["context"]
    assert [h["id"] for h in prompt["legalHeroes"]] == ["201", "203"]


@pytest.mark.parametrize("hand", [1, 5, 6])
def test_unverified_stats_in_model_reason_fall_back_to_local_explanation(client, monkeypatch, hand):
    context = position(hand, 2)
    reason = "胜率 99%，出场 999 局。"
    reply = (dict(heroIds=["200", "201"], lanes=["中路", "打野"], reason=reason, risk="风险", response="应对")
             if hand == 6 else {"recommendations": [{**row, "reason": reason} for row in suggest(2)]})
    calls = mock_provider(monkeypatch, reply)
    result = post(client, context, estimate=False)
    assert result.status_code == 200 and len(calls) == 1
    body = result.json()
    for row in body["recommendations"]:
        option = next(o for o in body["decision"]["options"] if row["heroId"] in o["heroIds"])
        assert option["reason"] in row["reason"] and "99" not in row["reason"]
        assert "事实依据" not in row["reason"] and "战术推断" not in row["reason"]


@pytest.mark.parametrize("hand", [5, 6])
def test_refusal_overrides_valid_recommendations(client, monkeypatch, hand):
    reply = (dict(heroIds=["200", "201"], lanes=["中路", "打野"], reason="压线", risk="脱节", response="拉开")
             if hand == 6 else {"recommendations": suggest(2)})
    calls = mock_provider(monkeypatch, reply, refusal=True)
    result = post(client, position(hand, 2), estimate=False)
    assert result.status_code == 502 and len(calls) == 1
    assert "private-refusal" not in result.text and "recommendations" not in result.json()


@pytest.mark.parametrize(("field", "claim"), [
    ("risk", "交手 10 局输 9 局"), ("response", "换线能提高胜率 20%"),
    ("response", "提高胜率两成"), ("risk", "脱节\n事实依据 · 胜率较低"),
])
def test_pair_falls_back_only_for_unverified_field(client, monkeypatch, field, claim):
    from bpmind.draft.decision import decision
    from bpmind.schemas import Context

    context = position(6, 2)
    local = decision(Context.model_validate(context)).options[0]
    reply = dict(heroIds=local.hero_ids, lanes=local.lanes, reason="中野配合", risk="转线易脱节", response="等队友靠近")
    calls = mock_provider(monkeypatch, {**reply, field: claim})
    result = post(client, context, estimate=False)
    assert result.status_code == 200 and len(calls) == 1
    selected = result.json()["decision"]["options"][0]
    assert selected["reason"] == "战术推断 · 中野配合"
    for key in ("risk", "response"):
        assert selected[key] == (getattr(local, key) if key == field else reply[key])


@pytest.mark.parametrize("hand", [6, 8, 18])
def test_pair_returns_one_complete_option_in_one_request(client, monkeypatch, hand):
    context = position(hand)
    result = dict(heroIds=["200", "203"], lanes=["中路", "打野"], reason="中野联动", risk="有被反打风险", response="注意保护")
    captured = mock_provider(monkeypatch, result)
    response = post(client, context, estimate=False)
    assert response.status_code == 200
    body = response.json()
    assert len(captured) == 1 and captured[0]["text"]["format"]["strict"]
    assert [r["heroId"] for r in body["recommendations"]] == result["heroIds"]
    assert body["decision"]["options"][0]["heroIds"] == result["heroIds"]
    assert body["decision"]["options"][0]["risk"] == result["risk"]
    assert len(body["decision"]["options"]) == 3


@pytest.mark.parametrize("ids,lanes", [
    (["200"], ["中路"]), (["200", "202"], ["中路", "中路"]),
    (["200", "201"], ["打野", "中路"]), (["200", "999"], ["中路", "打野"]),
    (["200", "200"], ["中路", "中路"]),
])
def test_bad_pair_is_never_pinned(client, monkeypatch, ids, lanes):
    captured = mock_provider(monkeypatch, dict(heroIds=ids, lanes=lanes, reason="理由", risk="风险", response="应对"))
    assert post(client, position(), estimate=False).status_code == 502
    assert len(captured) == 1


def test_no_viable_pair_does_not_call_model(client, monkeypatch):
    captured = mock_provider(monkeypatch, None)
    ctx = position()
    for h in ctx["legalHeroes"]:
        h["lanes"] = ["中路"]
    response = post(client, ctx, estimate=False)
    assert not captured and not response.json()["recommendations"]
    assert "无可同时分配" in response.json()["decision"]["source"]
