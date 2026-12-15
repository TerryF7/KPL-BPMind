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
    context = {"game": 1, "turn": hand, "history": history, "bestOf": 3, "globalBP": True,
               "gameVersion": "合成版本", "legalHeroes": []}
    if hand <= len(order):
        kind, side = order[hand - 1]
        context.update(kind=kind, side=side, team="A" if side == "blue" else "B", phase="合成阶段",
                       legalHeroes=[{"id": str(200 + i), "name": f"合成候选{i}", "roles": ["法师"],
                                     "lanes": ["中路"]} for i in range(candidates)])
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


def mock_provider(monkeypatch, result, status="completed"):
    captured = []
    def endpoint(request):
        captured.append(json.loads(request.content))
        assert request.url.path == "/v1/responses"
        return httpx.Response(200, json={
            "object": "response", "status": status, "id": "analysis-fixture",
            "output": [{"id": "msg_analysis", "type": "message", "role": "assistant", "content": [
                {"type": "output_text", "text": json.dumps(result), "annotations": []},
            ]}],
        })
    monkeypatch.setattr("openai.AsyncOpenAI", lambda **kwargs: AsyncOpenAI(
        **kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(endpoint)),
    ))
    return captured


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
    assert budgets == [1000, 1200]
    assert len(sessions) == 2 and all(session.is_closed for session in sessions)


@pytest.mark.parametrize(("hand", "pool", "recommend", "estimate", "count", "forecast"), [
    (1, 6, True, True, 5, False), (5, 2, True, True, 2, False), (6, 5, True, True, 3, True),
    (6, 4, True, False, 4, False), (6, 0, False, True, 0, True), (21, 0, True, True, 0, True),
])
def test_outputs_are_legal_and_relative_to_confirmed_lineups(
        client, monkeypatch, hand, pool, recommend, estimate, count, forecast):
    choices = suggest(count)
    captured = mock_provider(monkeypatch, {"recommendations": choices})
    context = position(hand, pool)
    result = post(client, context, recommend, estimate)
    assert result.status_code == 200 and len(captured) == int(bool(count))
    assert result.json()["recommendations"] == choices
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
    payload = json.loads(snapshot["content"])
    assert payload["context"]["history"] == context["history"]
    assert ("legalHeroes" in payload["context"]) == bool(count)
    assert payload["recommendations"] and "winEstimate" not in payload
    assert captured[0]["store"] is False and captured[0]["text"]["format"]["strict"] is True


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
    captured = mock_provider(monkeypatch, {"recommendations": suggest(3)})
    assert post(client, context, estimate=False).status_code == 200
    snapshot = json.loads(captured[0]["input"][1]["content"])["context"]
    assert snapshot["laneGaps"]["blue"] == "分路冲突"
    assert sorted(snapshot["laneGaps"]["red"]) == [["中路"], ["游走"]]
    assert snapshot["legalHeroes"] == context["legalHeroes"]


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
    captured = mock_provider(monkeypatch, {"recommendations": suggest(3)})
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
    {"decisionDate": "2026-10-06", "start": "2026-08-01"},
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
    assert post(client, position(), estimate=False).status_code == 502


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

    context = position(6)
    context["bpReference"] = {"decisionDate": "2026-10-10", "leagueId": "20260004"}
    monkeypatch.setenv("BPMIND_CHOICE", "1")
    monkeypatch.setattr(prompts, "preference", lambda _: {"rows": [{"heroId": "200"}]})
    monkeypatch.setattr(prompts, "current_relations", lambda _: None)
    captured = mock_provider(monkeypatch, {"recommendations": suggest(3)})
    assert post(client, context, estimate=False).status_code == 200
    assert "choiceEvidence" in captured[0]["input"][1]["content"]
    context.pop("bpReference")
    captured = mock_provider(monkeypatch, {"recommendations": suggest(3)})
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


def test_live_recommendations_keep_unseen_as_secondary_choices(client, monkeypatch):
    sample = dict(league="20260004", name="合成赛事", games=10, counts={"201": {"发育路": 4}, "203": {"中路": 1}})
    monkeypatch.setattr("bpmind.history.lanes.current_lanes", lambda _: sample)
    choices = suggest(4)
    captured = mock_provider(monkeypatch, {"recommendations": choices})
    context = position(1, 4)
    context["bpReference"] = {"decisionDate": "2026-12-15"}
    response = post(client, context, estimate=False)
    assert response.status_code == 200
    rows = response.json()["recommendations"]
    assert [h["heroId"] for h in rows] == ["201", "203", "200", "202"]
    assert rows[:2] == [choices[1], choices[3]]
    assert all("本届未出场" in row["reason"] for row in rows[2:])
    prompt = json.loads(captured[0]["input"][1]["content"])["context"]
    assert [h["id"] for h in prompt["legalHeroes"]] == ["201", "203", "200", "202"]
