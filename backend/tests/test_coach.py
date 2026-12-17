"""使用合成局面和离线模型响应验证网页入口。"""

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import AsyncOpenAI

from bpmind.api import app
from bpmind.model import store as model_store
from bpmind.model.connection import PROVIDER_URLS, CoachError, ModelConnection
from bpmind.schemas import ChatRequest
from bpmind.services import coach


@pytest.fixture(autouse=True)
def offline_environment(monkeypatch, tmp_path):
    monkeypatch.setattr(model_store, "SETTINGS_FILE", tmp_path / "settings" / "model-connection.json")
    monkeypatch.setenv("OPENAI_API_KEY", "ignored-env-key")
    monkeypatch.setenv("OPENAI_MODEL", "ignored-env-model")


@pytest.fixture
def client():
    with TestClient(app, base_url="http://127.0.0.1:8000") as session:
        yield session


@pytest.fixture
def question():
    return {
        "context": {
            "game": 1, "turn": 1, "team": "A", "side": "blue", "kind": "ban",
            "phase": "第一轮禁用", "history": [], "legalHeroes": [
                {"id": "101", "name": "合成英雄", "roles": ["辅助"], "lanes": ["游走"]},
            ],
            "bestOf": 3, "globalBP": True, "gameVersion": "合成版本",
        },
        "messages": [{"role": "user", "content": "请调用候选工具核对，当前可以禁谁？"}],
    }


def test_no_credentials(client, question):
    assert client.get("/api/ai/status").json() == {"available": False}
    assert client.post("/api/ai/chat", json=question).status_code == 503


def test_invalid_snapshot_or_message_role(client, question):
    question["context"]["turn"] = 2
    assert client.post("/api/ai/chat", json=question).status_code == 422
    question["context"]["turn"] = 1
    question["messages"][0]["role"] = "developer"
    assert client.post("/api/ai/chat", json=question).status_code == 422


def test_only_local_host_and_browser_origin(client, question):
    assert client.post("/api/ai/chat", json=question, headers={"origin": "https://foreign.example"}).status_code == 403
    assert client.get("/api/ai/status", headers={"host": "foreign.example"}).status_code == 400
    assert client.get("/api/ai/status", headers={"origin": "http://localhost:5173"}).status_code == 200


def provider_response(payload, output, round_number=1, *, status="completed"):
    return httpx.Response(200, json={
        "id": f"resp_{round_number}", "object": "response", "created_at": 0, "status": status,
        "model": payload["model"], "output": output, "parallel_tool_calls": False,
        "tool_choice": payload.get("tool_choice", "auto"), "tools": payload.get("tools", []),
        "text": payload.get("text", {"format": {"type": "text"}}),
    })


def assert_conversation(payload, question):
    snapshot, *conversation = [item for item in payload["input"] if item.get("role") in ("user", "assistant")]
    data = json.loads(snapshot["content"])
    data.pop("decision", None)
    assert snapshot["role"] == "user" and data == question["context"]
    for item, original in zip(conversation, question["messages"], strict=True):
        content = item["content"]
        value = content if isinstance(content, str) else "".join(block["text"] for block in content)
        expected = original["content"]
        if position := original.get("position"):
            expected = f"第 {position['game']} 局 · 第 {position['turn']} 手：{expected}"
        assert (item["role"], value) == (original["role"], expected)


@pytest.mark.parametrize("upstream_status", [200, 429])
def test_model_transport_and_errors(client, question, monkeypatch, upstream_status):
    model_store.save(ModelConnection("openai", "offline-model", "offline-test-only"))
    question["messages"] = [
        {"role": "user", "content": "谁在行动？", "position": {"game": 1, "turn": 1}},
        {"role": "assistant", "content": "蓝方。"},
        {"role": "user", "content": "为什么先确认禁用再选人？"},
    ]

    def model_endpoint(request):
        body = json.loads(request.content)
        assert body["model"] == "offline-model"
        assert body["store"] is False
        assert_conversation(body, question)
        if upstream_status != 200:
            return httpx.Response(upstream_status, json={"error": {"message": "private-upstream-details"}})
        return provider_response(body, [assistant_message("蓝方可禁合成英雄。")])

    monkeypatch.setattr("openai.AsyncOpenAI", lambda **kwargs: AsyncOpenAI(
        **kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(model_endpoint)),
    ))
    assert client.get("/api/ai/status").json()["available"] is True
    response = client.post("/api/ai/chat", json=question)
    if upstream_status == 200:
        assert response.json() == {"reply": "蓝方可禁合成英雄。"}
    else:
        assert response.status_code == 502
        assert "private-upstream-details" not in response.text


def sdk_scenario(monkeypatch, responder, *, status="completed"):
    model_store.save(ModelConnection("openai", "offline-model", "offline-test-only"))
    captured = []

    def endpoint(request):
        payload = json.loads(request.content)
        captured.append(payload)
        items = responder(len(captured), payload)
        return provider_response(payload, items, len(captured), status=status)

    monkeypatch.setattr("openai.AsyncOpenAI", lambda **kwargs: AsyncOpenAI(
        **kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(endpoint)),
    ))
    return captured


def function_item(lane="游走", **updates):
    return {
        "type": "function_call", "id": "fc_1", "name": "list_legal_heroes",
        "call_id": "call_synthetic", "arguments": json.dumps({"lane": lane}, ensure_ascii=False), **updates,
    }


def assistant_message(text):
    return {"id": "msg_synthetic", "status": "completed", "type": "message", "role": "assistant", "content": [
        {"type": "output_text", "text": text, "annotations": []},
    ]}


@pytest.mark.parametrize("tool", [False, True])
def test_refusal_overrides_text_and_prevents_tool_use(client, question, monkeypatch, tool):
    if not tool:
        question["messages"][-1]["content"] = "什么是节奏？"
    message = assistant_message("private-draft")
    message["content"].insert(0, {"type": "refusal", "refusal": "private-refusal"})
    output = [message, function_item()] if tool else [message]
    calls = sdk_scenario(monkeypatch, lambda *_: output)
    result = client.post("/api/ai/chat", json=question)
    assert result.status_code == 502 and len(calls) == 1
    assert "private" not in result.text


def test_metadata_refusal_overrides_completed_text():
    from langchain_core.messages import AIMessage
    from bpmind.agent.replies import validate_response

    reply = AIMessage(content="private-draft", response_metadata={
        "status": "completed", "normalized_finish_reason": "refusal",
    })
    with pytest.raises(ValueError):
        validate_response(reply)


@pytest.mark.parametrize("direct", [True, False])
@pytest.mark.parametrize("output", [None, [None], [{"type": "message", "content": None}]])
def test_malformed_success_response_is_rejected_once(client, question, monkeypatch, direct, output):
    if direct:
        question["messages"][-1]["content"] = "为什么要先确认禁用再选人？"
    captured = sdk_scenario(monkeypatch, lambda *_: output)
    response = client.post("/api/ai/chat", json=question)
    assert response.status_code == 502 and len(captured) == 1
    assert "reply" not in response.json() and "evidence" not in response.json()


@pytest.mark.parametrize(("lane", "expected_ids"), [("游走", ["101", "104"]), (None, ["101", "102", "103", "104"]), ("发育路", [])])
def test_tool_returns_the_entire_lookup_with_catalogue_fields(client, question, monkeypatch, lane, expected_ids):
    candidates = question["context"]["legalHeroes"]
    candidates += [
        {"id": "102", "name": "仅职业辅助", "roles": ["辅助"], "lanes": ["中路"]},
        {"id": "103", "name": "分路未知", "roles": ["辅助"], "lanes": []},
        {"id": "104", "name": "双分路", "roles": ["坦克"], "lanes": ["打野", "游走"]},
    ]
    question["messages"][0]["content"] = f"请调用候选工具核对，对手已选大乔，本手可禁用的{lane or ''}英雄有哪些？"

    def model_answer(round_number, payload):
        assert payload["store"] is False
        if round_number == 1:
            assert payload["tool_choice"] == "required"
            tool, = payload["tools"]
            assert tool["name"] == "list_legal_heroes"
            assert set(tool["parameters"]["properties"]) == {"lane"}
            assert "reasoning.encrypted_content" in payload["include"]
            return [
                {"type": "reasoning", "id": "rs_fixture", "summary": [], "encrypted_content": "synthetic-reasoning"},
                function_item(lane), assistant_message("模型伪造的清单"),
            ]
        assert round_number == 2
        assert not payload.get("tools") and "previous_response_id" not in payload
        assert payload["text"]["format"]["type"] == "json_schema" and payload["text"]["format"]["strict"] is True
        assert any(item.get("encrypted_content") == "synthetic-reasoning" for item in payload["input"])
        result, = (item for item in payload["input"] if item.get("type") == "function_call_output")
        assert result["type"] == "function_call_output" and result["call_id"] == "call_synthetic"
        evidence = json.loads(result["output"])
        assert [h["id"] for h in evidence["heroes"]] == expected_ids
        return [assistant_message(json.dumps({
            "callId": evidence["callId"], "exampleHeroId": expected_ids[-1] if expected_ids else None,
        }))]

    captured = sdk_scenario(monkeypatch, model_answer)
    response = client.post("/api/ai/chat", json=question)
    assert response.status_code == 200
    result = response.json()
    assert "模型伪造" not in result["reply"]
    assert result["evidence"] == {
        "callId": "call_synthetic", "lane": lane, "unknownLaneCount": 1,
        "heroes": [{k: h[k] for k in ("id", "name", "lanes")} for h in candidates if h["id"] in expected_ids],
    }
    assert len(captured) == 2


@pytest.mark.parametrize("bad_result", [
    [assistant_message("没有工具也可以断言")], [function_item("中路")],
    [function_item(), function_item(id="fc_2", call_id="call_second")],
    [function_item(name="read_file")], [function_item(name="task")], [function_item(name="other_tool")],
    [function_item(arguments="{")], [function_item(call_id=" ")],
    {"callId": "伪造的证据", "exampleHeroId": "101"},
    {"callId": "call_synthetic", "exampleHeroId": "999"},
    {"callId": "call_synthetic", "exampleHeroId": None},
])
def test_invalid_tool_or_citation_never_becomes_a_verified_answer(client, question, monkeypatch, bad_result):
    question["messages"][0]["content"] = "请调用候选工具核对，本手有哪些游走可禁？"

    def responder(round_number, payload):
        if isinstance(bad_result, list):
            assert round_number == 1
            return bad_result
        return [function_item()] if round_number == 1 else [assistant_message(json.dumps(bad_result))]

    captured = sdk_scenario(monkeypatch, responder)
    response = client.post("/api/ai/chat", json=question)
    assert response.status_code == 502 and "evidence" not in response.json()
    assert len(captured) == (1 if isinstance(bad_result, list) else 2)


@pytest.mark.parametrize("confirmation", [
    function_item(name="write_file"), assistant_message("格式无效"),
    {"type": "message", "role": "assistant", "id": "msg_refusal", "status": "completed",
     "content": [{"type": "refusal", "refusal": "synthetic private refusal"}]},
])
def test_invalid_confirmation_stops_after_two_model_calls(client, question, monkeypatch, confirmation):
    def responder(round_number, payload):
        assert round_number <= 2
        if round_number == 1:
            return [function_item(lane=None)]
        assert not payload.get("tools")
        return [confirmation]

    captured = sdk_scenario(monkeypatch, responder)
    result = client.post("/api/ai/chat", json=question)
    assert result.status_code == 502 and "evidence" not in result.json()
    assert "synthetic private refusal" not in result.text
    assert len(captured) == 2


@pytest.mark.parametrize(("status", "text", "expected"), [
    ("completed", "  先看对方的摇摆位。  ", 200),
    ("completed", "   ", 502),
    ("incomplete", "未完成的合成建议", 502),
])
def test_direct_reply_preserves_context_without_building_agent(client, question, monkeypatch, status, text, expected):
    def unexpected(*args, **kwargs):
        raise AssertionError("未开放工具的问答不应构建 Agent")

    monkeypatch.setattr("bpmind.agent._load_tool_runner", unexpected)
    question["messages"][0]["position"] = {"game": 1, "turn": 1}
    question["messages"] += [
        {"role": "assistant", "content": "蓝方可以禁合成英雄。"},
        {"role": "user", "content": "请给本手禁用建议。"},
    ]
    captured = sdk_scenario(monkeypatch, lambda *_: [assistant_message(text)], status=status)
    response = client.post("/api/ai/chat", json=question)
    payload, = captured
    assert not payload.get("tools") and payload["store"] is False
    assert_conversation(payload, question)
    assert response.status_code == expected
    if expected == 200:
        assert response.json() == {"reply": text.strip()}
    else:
        assert "reply" not in response.json() and "evidence" not in response.json()


def test_unrequested_tool_call_is_rejected_before_execution(client, question, monkeypatch):
    question["messages"][0]["content"] = "上一局有哪些游走可选？"
    captured = sdk_scenario(monkeypatch, lambda *_: [function_item()])
    result = client.post("/api/ai/chat", json=question)
    assert result.status_code == 502 and len(captured) == 1
    assert not captured[0].get("tools")


@pytest.mark.parametrize("turn", [1, 5, 6, 7, 8, 18])
def test_round_advice_uses_current_window_not_previous_lane_list(client, question, monkeypatch, turn):
    from kpl_core.rules import TURNS

    ctx = question["context"]
    ctx["legalHeroes"].append(dict(id="102", name="合成中单", roles=[], lanes=["中路"]))
    camp, kind = TURNS[turn - 1]
    ctx.update(turn=turn, side="blue" if camp == 1 else "red", team="A" if camp == 1 else "B", kind=kind,
               phase="第一轮禁用" if kind == "ban" else "第一轮选择",
               history=[dict(side="blue" if c == 1 else "red", kind=k, heroId=str(i), hero=f"已操作{i}")
                        for i, (c, k) in enumerate(TURNS[:turn-1], 1)])
    question["messages"] = [
        {"role": "user", "content": "我偏好保护。本手有哪些游走？", "position": {"game": 1, "turn": 1}},
        {"role": "assistant", "content": "旧的游走名单"},
        {"role": "user", "content": "这一轮的 BP 推荐"},
    ]
    for side in ("blue", "red"):
        positions = iter(["对抗路", "发育路", "打野", "中路"])
        for action in ctx["history"]:
            if action["kind"] == "pick" and action["side"] == side:
                action["lanes"] = [next(positions)]
    choice = dict(heroIds=["101", "102"], lanes=["游走", "中路"], reason="合成建议", risk="风险", response="应对")
    captured = sdk_scenario(monkeypatch, lambda *_: [assistant_message(json.dumps(choice))])
    result = client.post("/api/ai/chat", json=question)
    reply = result.json()["reply"]
    if turn not in (6, 8, 18):
        assert not captured and "合成英雄" in reply and " + " not in reply
        return
    assert "合成英雄（游走） + 合成中单（中路）" in reply and "合成建议" in reply
    body, = captured
    assert not body.get("tools") and body["max_output_tokens"] == 2000
    instructions, snapshot, message = body["input"]
    assert "同时推荐两名" in instructions["content"] and "当前用户明确偏好：保护" in instructions["content"]
    assert json.loads(snapshot["content"])["legalHeroes"] == ctx["legalHeroes"]
    assert message["content"] == "这一轮的 BP 推荐"


def test_edited_round_advice_preserves_followup(client, question, monkeypatch):
    question["messages"][0]["position"] = {"game": 1, "turn": 1}
    question["messages"] += [
        {"role": "assistant", "content": "上次建议"},
        {"role": "user", "content": "这一轮的 BP 推荐，请解释刚才的选择。"},
    ]
    captured = sdk_scenario(monkeypatch, lambda *_: [assistant_message("   ")])
    result = client.post("/api/ai/chat", json=question)
    assert result.status_code == 502
    body, = captured
    assert body["max_output_tokens"] == 1000
    assert_conversation(body, question)


def test_open_question_can_use_the_confirmed_pool(client, question, monkeypatch):
    question["messages"][0]["content"] = "如果优先看游走呢？"

    def responder(round_number, payload):
        if round_number == 1:
            assert payload.get("tool_choice", "auto") == "auto"
            return [function_item()]
        assert round_number == 2
        return [assistant_message(json.dumps({"callId": "call_synthetic", "exampleHeroId": "101"}))]

    captured = sdk_scenario(monkeypatch, responder)
    result = client.post("/api/ai/chat", json=question)
    assert result.status_code == 200 and len(captured) == 2
    assert result.json()["evidence"]["heroes"] == [{"id": "101", "name": "合成英雄", "lanes": ["游走"]}]


@pytest.mark.parametrize(("hero", "league", "expected_count"), [
    ("墨子", "2026 KPL 夏季赛", 28),
    ("不存在的测试英雄", "20260003", 0),
])
def test_chat_passes_historical_lane_query_to_the_model(client, question, monkeypatch, hero, league, expected_count):
    question["messages"][0]["content"] = f"历史上{hero}在{league}的分路分布如何？"
    params = {"hero": hero, "league": league, "start": "2026-06-01", "end": "2026-09-30"}

    def responder(round_number, payload):
        if round_number == 1:
            tool, = payload["tools"]
            assert tool["name"] == "get_hero_lane_stats"
            assert tool["strict"] is True
            assert set(tool["parameters"]["required"]) == set(params)
            return [function_item(name=tool["name"], arguments=json.dumps(params, ensure_ascii=False))]
        assert round_number == 2 and not payload.get("tools")
        result, = (item for item in payload["input"] if item.get("type") == "function_call_output")
        assert result["call_id"] == "call_synthetic"
        statistics = json.loads(result["output"])
        assert {key: statistics[key] for key in params} == params
        if expected_count:
            row, = statistics["rows"]
            assert row["repeated_lane_appearances"] == 0
            assert (row["position_name"], row["appearances"], row["missing_appearances"]) == (
                "游走", expected_count, 0,
            )
            return [assistant_message(f"墨子在这项赛事走游走 {expected_count} 次。")]
        assert statistics["rows"] == []
        return [assistant_message("该范围没有匹配记录。")]

    captured = sdk_scenario(monkeypatch, responder)
    response = client.post("/api/ai/chat", json=question)
    assert len(captured) == 2 and response.status_code == 200
    assert response.json() == {"reply": (
        f"墨子在这项赛事走游走 {expected_count} 次。" if expected_count else "该范围没有匹配记录。"
    )}


def test_historical_lane_query_does_not_run_with_reversed_dates(client, question, monkeypatch):
    monkeypatch.setattr("bpmind.tools.hero_lane_stats.query_hero_lanes",
                        lambda **kw: pytest.fail("错误日期不得执行查询"))
    question["messages"][0]["content"] = "查墨子在历史赛事的分路统计。"
    arguments = {"hero": "墨子", "league": None, "start": "2026-09-30", "end": "2026-06-01"}
    captured = sdk_scenario(monkeypatch, lambda *_: [
        function_item(name="get_hero_lane_stats", arguments=json.dumps(arguments)),
    ])
    assert client.post("/api/ai/chat", json=question).status_code == 502
    assert len(captured) == 2
    assert "起止日期颠倒" in str(captured[-1]["input"])


def test_replay_relation_tool_cannot_query_outside_reference_series(client, question, monkeypatch):
    from bpmind.tools import bp_relations

    question["context"]["bpReference"] = {
        "decisionDate": "2026-09-05", "leagueId": "20260003", "matchIds": ["98765"],
    }
    question["messages"][0]["content"] = "历史比赛里合成英雄通常和谁搭配？"
    calls = []

    def query(hero, **kwargs):
        calls.append((hero, kwargs["match_ids"], kwargs["before"].isoformat()))
        return {"rows": [], "heroes": {}, "games": 2}

    def responder(round_number, payload):
        if round_number == 1:
            tool, = payload["tools"]
            assert tool["name"] == "get_bp_relations"
            assert set(tool["parameters"]["properties"]) == {"hero", "turn"}
            return [function_item(name=tool["name"], arguments=json.dumps({"hero": "合成英雄", "turn": None}))]
        assert not payload.get("tools")
        evidence, = (item for item in payload["input"] if item.get("type") == "function_call_output")
        assert json.loads(evidence["output"])["games"] == 2
        return [assistant_message("指定范围内暂无足够的搭配样本。")]

    monkeypatch.setattr(bp_relations, "query_hero_relations", query)
    captured = sdk_scenario(monkeypatch, responder)
    assert client.post("/api/ai/chat", json=question).status_code == 200
    assert len(captured) == 2 and calls == [("合成英雄", ("98765",), "2026-09-05")]

    captured = sdk_scenario(monkeypatch, lambda *_: [function_item(
        name="get_bp_relations", arguments=json.dumps({"hero": "合成英雄", "turn": None, "before": "2026-11-01"}),
    )])
    assert client.post("/api/ai/chat", json=question).status_code == 502
    assert len(captured) == len(calls) == 1


def test_full_snapshot_and_tool_result_stay_inline(client, question, monkeypatch):
    # A maximum-size synthetic catalogue exceeds the harness's default offload thresholds.
    labels = [f"合成标注{i}" + "字" * 72 for i in range(12)]
    heroes = [
        {"id": str(100 + i), "name": f"合成英雄{i}", "roles": labels, "lanes": labels}
        for i in range(256)
    ]
    question["context"]["legalHeroes"] = heroes

    def responder(round_number, payload):
        if round_number == 1:
            snapshot = next(item for item in payload["input"] if item.get("role") == "user")
            assert len(json.loads(snapshot["content"])["legalHeroes"]) == len(heroes)
            return [function_item(lane=None)]
        assert round_number == 2
        result, = (item for item in payload["input"] if item.get("type") == "function_call_output")
        evidence = json.loads(result["output"])
        assert len(evidence["heroes"]) == len(heroes)
        return [assistant_message(json.dumps({"callId": evidence["callId"], "exampleHeroId": heroes[-1]["id"]}))]

    captured = sdk_scenario(monkeypatch, responder)
    response = client.post("/api/ai/chat", json=question)
    assert response.status_code == 200 and len(captured) == 2
    assert len(response.json()["evidence"]["heroes"]) == len(heroes)


@pytest.mark.parametrize(("text", "policy"), [
    ("本手可选择的游走英雄有哪些？", "required"),
    ("轮到蓝方选人，还能选哪些游走英雄？", "required"),
    ("有哪些风险？", "auto"), ("列出几个电竞术语", "auto"),
    ("本手辅助职业有哪些可选？", "none"),
    ("上一局有哪些游走可选？", "none"), ("红方这手有哪些游走可选？", "none"),
    ("本手可禁用的游走英雄有哪些？", "none"),
    ("结合当前已确认的 BP 给出一条本手建议。", "none"),
])
def test_open_questions_and_current_side_scope(client, question, monkeypatch, text, policy):
    question["context"].update(kind="pick", turn=5, phase="第一轮选择", history=[
        dict(kind="ban", side=side, heroId=str(300 + i), hero=f"合成禁用{i}")
        for i, side in enumerate(("blue", "red", "blue", "red"))
    ])
    question["messages"][0]["content"] = text
    captured = sdk_scenario(monkeypatch, lambda _, payload: [assistant_message("战术讨论")])
    response = client.post("/api/ai/chat", json=question)
    if policy == "required":
        assert not captured and response.json()["evidence"]["lane"] == "游走"
        return
    assert len(captured) == 1
    if policy == "none":
        assert not captured[0].get("tools")
    else:
        expected = ["list_legal_heroes"]
        if policy == "auto":
            expected.append("get_hero_lane_stats")
        assert [tool["name"] for tool in captured[0]["tools"]] == expected
        assert captured[0].get("tool_choice", "auto") == policy
    assert response.json() == {"reply": "战术讨论"}


@pytest.mark.parametrize(("provider", "address"), [
    ("openai", "https://api.openai.com/v1/responses"),
    ("openrouter", "https://openrouter.ai/api/v1/responses"),
    ("deepseek", "https://api.deepseek.com/responses"),
    ("qwen", "https://maas.qianwenaiapi.com/compatible-mode/v1/responses"),
])
def test_panel_saves_and_uses_verified_connection(client, question, monkeypatch, provider, address):
    headers = {"Authorization": "Bearer synthetic-panel-key", "X-BPMind-Provider": provider,
               "X-BPMind-Model": "selected/model", "X-BPMind-Base-Url": PROVIDER_URLS[provider]}
    received = []
    monkeypatch.setenv("OPENAI_CUSTOM_HEADERS", "authorization: Bearer ignored-env-header")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://unused.example/v1")
    monkeypatch.setenv("OPENAI_ORG_ID", "unrelated-org")
    monkeypatch.setenv("OPENAI_PROJECT_ID", "unrelated-project")

    def endpoint(request):
        assert request.headers["Authorization"] == headers["Authorization"]
        assert "openai-organization" not in request.headers and "openai-project" not in request.headers
        if request.method == "GET":
            endpoint = "key" if provider == "openrouter" else "models"
            assert str(request.url) == address.removesuffix("responses") + endpoint
            assert not request.content
            received.append(endpoint)
            return httpx.Response(200, json={"data": {"label": "synthetic"} if provider == "openrouter" else []})
        assert request.method == "POST" and str(request.url) == address
        body = json.loads(request.content)
        assert body["model"] == "selected/model" and body["store"] is False
        received.append(body["input"])
        if body.get("tools"):
            output = [function_item(lane=None)]
        else:
            output = [assistant_message(json.dumps({"callId": "call_synthetic", "exampleHeroId": "101"}))]
        return provider_response(body, output, len(received))

    monkeypatch.setattr("openai.AsyncOpenAI", lambda **kwargs: AsyncOpenAI(
        **kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(endpoint)),
    ))
    result = client.post("/api/ai/connection/test", headers=headers)
    assert result.status_code == 200 and "synthetic-panel-key" not in result.text
    assert received == ["key" if provider == "openrouter" else "models"]
    metadata = result.json()["connection"]
    assert set(metadata) == {"provider", "model", "baseUrl", "id"}
    assert metadata["baseUrl"] == PROVIDER_URLS[provider]
    assert model_store.SETTINGS_FILE.stat().st_mode & 0o777 == 0o600
    with TestClient(app, base_url="http://localhost") as reopened:
        assert reopened.get("/api/ai/status").json() == result.json()
        saved = {"X-BPMind-Connection": metadata["id"]}
        probe = reopened.post("/api/ai/connection/test", headers=saved)
        assert probe.status_code == 200 and probe.json() == result.json()
        assert "synthetic-panel-key" not in probe.text
        restore_path = "/api/ai/connection/restore-key"
        assert reopened.post("/api/ai/connection/copy-key", headers=saved).status_code == 404
        assert reopened.post(restore_path, headers=saved).status_code == 403
        same_origin = {"Sec-Fetch-Site": "same-origin"}
        assert reopened.post(restore_path, headers=same_origin).status_code == 422
        assert reopened.post(restore_path, headers={**same_origin, "X-BPMind-Connection": "stale"}).status_code == 409
        restored = reopened.post(restore_path, headers={**same_origin, **saved})
        assert restored.status_code == 200 and restored.json() == {"apiKey": "synthetic-panel-key"}
        assert restored.headers["cache-control"] == "no-store"
        assert received == ["key" if provider == "openrouter" else "models"] * 2
        result = reopened.post("/api/ai/chat", headers=saved, json=question)
    assert result.status_code == 200 and result.json()["evidence"]["heroes"][0]["id"] == "101"
    assert len(received) == 4
    assert "synthetic-panel-key" not in str(received)
    assert client.delete("/api/ai/connection", headers={"x-bpmind-connection": "old-id"}).status_code == 409
    assert client.delete("/api/ai/connection", headers={"x-bpmind-connection": metadata["id"]}).status_code == 204
    assert not model_store.SETTINGS_FILE.exists()
    assert client.get("/api/ai/status").json() == {"available": False}
    assert client.post("/api/ai/chat", json=question).status_code == 503


def test_panel_rejects_invalid_or_incomplete_settings_even_with_environment(client, question, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-env")
    monkeypatch.setenv("OPENAI_MODEL", "env-model")
    headers = {"Authorization": "Bearer private-test", "X-BPMind-Provider": "https://external.example",
               "X-BPMind-Model": "demo"}
    for invalid in (headers, {**headers, "X-BPMind-Provider": "openrouter"}, {"Authorization": "Bearer private-test"}):
        for endpoint, body in (("connection/test", None), ("chat", question)):
            result = client.post(f"/api/ai/{endpoint}", headers=invalid, json=body)
            assert result.status_code == 422 and "private-test" not in result.text
    assert client.post("/api/ai/connection/test").status_code == 422
    assert client.post("/api/ai/connection/test", headers={**headers, "Origin": "https://foreign.example"}).status_code == 403


@pytest.mark.parametrize(("status", "message"), [(401, "密钥"), (404, "端点"), (429, "额度")])
def test_probe_failure_hides_provider_error(client, monkeypatch, status, message):
    prior = model_store.save(ModelConnection("openrouter", "old-model", "retained-key"))

    def endpoint(request):
        return httpx.Response(status, json={"error": {"message": "synthetic-private-detail"}})

    monkeypatch.setattr("openai.AsyncOpenAI", lambda **kwargs: AsyncOpenAI(
        **kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(endpoint)),
    ))
    response = client.post("/api/ai/connection/test", headers={
        "X-BPMind-Provider": "openai", "X-BPMind-Base-Url": PROVIDER_URLS["openai"],
        "X-BPMind-Model": "offline", "Authorization": "Bearer synthetic-secret",
    })
    assert response.status_code == 502 and message in response.json()["detail"]
    assert "synthetic" not in response.text
    assert model_store.current() == prior


def test_failed_write_keeps_previous_connection_and_cleans_temporary_file(monkeypatch):
    previous = model_store.save(ModelConnection("openai", "old", "old-demo"))
    def fail_replace(*args):
        raise PermissionError
    monkeypatch.setattr(type(model_store.SETTINGS_FILE), "replace", fail_replace)
    with pytest.raises(CoachError, match="无法写入"):
        model_store.save(ModelConnection("openai", "new", "new-demo"))
    assert model_store.current() == previous
    assert list(model_store.SETTINGS_FILE.parent.iterdir()) == [model_store.SETTINGS_FILE]


@pytest.mark.parametrize(("submitted", "expected"), [
    ("https://proxy.example.com/openai/v1/", "https://proxy.example.com/openai/v1"),
    ("http://127.0.0.1:11434/v1/", "http://127.0.0.1:11434/v1"),
])
def test_custom_base_url_is_normalized_persisted_and_used(client, question, monkeypatch, submitted, expected):
    seen_urls = []

    def endpoint(request):
        seen_urls.append((request.method, str(request.url)))
        if request.method == "GET":
            return httpx.Response(200, json={"data": []})
        body = json.loads(request.content)
        return provider_response(body, [assistant_message("已通过自定义端点回复。")], len(seen_urls))

    monkeypatch.setattr("openai.AsyncOpenAI", lambda **kwargs: AsyncOpenAI(
        **kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(endpoint)),
    ))
    headers = {
        "Authorization": "Bearer custom-gateway-key",
        "X-BPMind-Provider": "openai",
        "X-BPMind-Model": "gpt-6-luna",
        "X-BPMind-Base-Url": submitted,
    }
    tested = client.post("/api/ai/connection/test", headers=headers)
    assert tested.status_code == 200
    metadata = tested.json()["connection"]
    assert metadata["baseUrl"] == expected
    assert client.get("/api/ai/status").json()["connection"]["baseUrl"] == expected
    question["messages"][0]["content"] = "结合当前已确认的 BP 给出一条本手建议。"
    reply = client.post("/api/ai/chat", headers={"X-BPMind-Connection": metadata["id"]}, json=question)
    assert reply.status_code == 200 and reply.json() == {"reply": "已通过自定义端点回复。"}
    assert seen_urls == [("GET", f"{expected}/models"), ("POST", f"{expected}/responses")]


@pytest.mark.parametrize("bad_url", [
    "", "api.openai.com/v1", "ftp://proxy.example/v1", "https://user:pass@proxy.example/v1",
    "https://proxy.example/v1?x=1", "https://proxy.example/v1#frag",
    "https://proxy.example/../v1", "https://proxy.example:99999/v1", "https://proxy.example/v1 bad",
])
def test_invalid_custom_base_url_is_rejected_and_blocked_on_chat(client, question, bad_url):
    prior = model_store.save(ModelConnection("openai", "saved-model", "saved-key"))
    headers = {
        "Authorization": "Bearer candidate-key",
        "X-BPMind-Provider": "openai",
        "X-BPMind-Model": "gpt-6-luna",
        "X-BPMind-Base-Url": bad_url,
    }
    assert client.post("/api/ai/connection/test", headers=headers).status_code == 422
    assert model_store.current() == prior
    assert client.post("/api/ai/chat", headers={"X-BPMind-Base-Url": "https://other.example/v1"}, json=question).status_code == 422


def test_saved_connection_requires_explicit_base_url(client):
    model_store.SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    model_store.SETTINGS_FILE.write_text(json.dumps({
        "id": "a" * 32, "provider": "openai", "model": "gpt-6-luna", "apiKey": "legacy-key",
    }), encoding="utf-8")
    response = client.get("/api/ai/status")
    assert response.status_code == 503
    assert "重新测试并保存" in response.json()["detail"]
    assert "legacy-key" not in response.text


@pytest.mark.parametrize(("scenario", "rounds", "queries"), [
    ("outside_scope", 1, 0), ("invalid_turn", 2, 0), ("repeat", 2, 1),
])
def test_history_query_boundaries(client, question, monkeypatch, scenario, rounds, queries):
    from bpmind.tools import bp_relations, hero_lane_stats

    question["context"]["bpReference"] = {
        "decisionDate": "2026-09-05", "leagueId": "20260003", "matchIds": ["98765"],
    }
    question["messages"][0]["content"] = "历史比赛里合成英雄和谁搭配？"
    calls = []

    def query(hero, **kwargs):
        calls.append(hero)
        return {"rows": [], "heroes": {}}

    monkeypatch.setattr(bp_relations, "query_hero_relations", query)
    monkeypatch.setattr(hero_lane_stats, "query_hero_lanes", lambda **kw: pytest.fail("回放不得查询全库"))

    def responder(number, payload):
        if number == 1 or scenario == "invalid_turn":
            assert [tool["name"] for tool in payload["tools"]] == ["get_bp_relations"]
        else:
            assert not payload.get("tools")
        if scenario == "outside_scope":
            args = {"hero": "合成英雄", "league": None, "start": None, "end": None}
            return [function_item(name="get_hero_lane_stats", arguments=json.dumps(args))]
        args = {"hero": "合成英雄", "turn": 21 if scenario == "invalid_turn" else 7}
        return [function_item(name="get_bp_relations", arguments=json.dumps(args), call_id=f"call_{number}")]

    captured = sdk_scenario(monkeypatch, responder)
    assert client.post("/api/ai/chat", json=question).status_code == 502
    assert len(captured) == rounds and calls == ["合成英雄"] * queries


def test_concurrent_answers_isolate_evidence_with_same_call_id(question, monkeypatch):
    import asyncio

    barrier = asyncio.Barrier(2)

    async def endpoint(request):
        payload = json.loads(request.content)
        if payload.get("tools"):
            await asyncio.wait_for(barrier.wait(), timeout=5)
            return provider_response(payload, [function_item(lane=None)])
        snapshot = next(item for item in payload["input"] if item.get("role") == "user")
        hero, = json.loads(snapshot["content"])["legalHeroes"]
        citation = {"callId": "call_synthetic", "exampleHeroId": hero["id"]}
        return provider_response(payload, [assistant_message(json.dumps(citation))], 2)

    monkeypatch.setattr("openai.AsyncOpenAI", lambda **kwargs: AsyncOpenAI(
        **kwargs, http_client=httpx.AsyncClient(transport=httpx.MockTransport(endpoint)),
    ))
    config = ModelConnection("openai", "offline-model", "offline-test-only")

    async def ask(hero_id):
        request = ChatRequest.model_validate(question)
        hero, = request.context.legal_heroes
        hero.id, hero.name = hero_id, f"合成英雄{hero_id}"
        return await coach.answer(request, config)

    async def run():
        return await asyncio.gather(ask("101"), ask("102"))

    for result, expected in zip(asyncio.run(run()), ("101", "102"), strict=True):
        assert result.evidence.callId == "call_synthetic"
        hero, = result.evidence.heroes
        assert hero.id == expected and f"合成英雄{expected}" in result.reply


@pytest.mark.parametrize("wrong_id", [False, True])
def test_review_and_current_draft_are_separate(client, question, monkeypatch, wrong_id):
    from bpmind.schemas import AnalyticsEvidence, AnalyticsFact

    def lookup(call_id, league, topic, **kwargs):
        assert (league, topic) == ("2026年总", "relations")
        return AnalyticsEvidence(callId=call_id, leagueId="20260004", league="合成年总", sourceVersion="合成",
                                 facts=[AnalyticsFact(label="合成交手", value="7/11")], notes=[])

    monkeypatch.setattr("bpmind.agent.review.query", lookup)
    question["messages"] = [{"role": "user", "content": "2026年总盾山和钟馗交手如何？本手推荐谁？"}]

    def responder(n, payload):
        if n == 1:
            assert len(payload["tools"]) == 5 and payload["tool_choice"] == "required"
            assert all("runtime" not in spec["parameters"]["properties"] for spec in payload["tools"])
            return [function_item(name="get_hero_relations", arguments=json.dumps({
                "trigger": "盾山", "candidate": "钟馗", "turn": 6, "context": "enemy"}))]
        assert not payload.get("tools")
        if n == 2:
            assert "7/11" in str(payload["input"])
            return [assistant_message(json.dumps({"callId": "wrong" if wrong_id else "call_synthetic",
                                                  "indices": [0]}))]
        assert n == 3 and "7/11" not in str(payload["input"]) and "legalHeroes" in str(payload["input"])
        return [assistant_message("合成建议")]

    sdk_scenario(monkeypatch, responder)
    result = client.post("/api/ai/chat", json=question)
    if wrong_id:
        assert result.status_code == 502
    else:
        assert result.status_code == 200
        assert result.json()["analyticsEvidence"]["facts"][0]["value"] == "7/11"
        assert "合成建议" in result.json()["reply"]


@pytest.mark.parametrize("name,params", [
    ("get_event_stats", {}),
    ("get_hero_stats", {"hero": "鲁班大师", "turn": None}),
    ("get_team_stats", {"team": "重庆狼队"}),
    ("get_player_stats", {"player": "梓墨", "team": None, "hero": None}),
])
def test_review_tool_reuses_prior_league_and_surfaces_misses(client, question, monkeypatch, name, params):
    from bpmind.history.tournament import LookupProblem

    calls = []

    def lookup(call_id, league, topic, **kwargs):
        calls.append((call_id, league, kwargs))
        raise LookupProblem("合成缺失报告")

    monkeypatch.setattr("bpmind.agent.review.query", lookup)
    question["messages"] = [{"role": "user", "content": "2026 夏季赛战绩", "position": {"game": 1, "turn": 1}},
                            {"role": "assistant", "content": "任意标题，旧结果 7/11",
                             "review": {"leagueId": "20260003", "topic": "event"}},
                            {"role": "user", "content": "那其他统计呢？"}]

    def respond(n, payload):
        if n == 1:
            return [function_item(name=name, arguments=json.dumps(params))]
        return [assistant_message(json.dumps({"callId": "call_synthetic", "indices": []}))]

    sdk_scenario(monkeypatch, respond)
    result = client.post("/api/ai/chat", json=question)
    assert calls == [("call_synthetic", "20260003", params)]
    assert result.json() == {"reply": "合成缺失报告"}


def test_previous_edition_reuses_verified_filters_without_copying_output(client, question, monkeypatch):
    from bpmind.history.tournament import LookupProblem

    calls = []

    def lookup(call_id, league, topic, **kwargs):
        calls.append((league, topic, kwargs))
        raise LookupProblem("合成缺失报告")

    monkeypatch.setattr("bpmind.agent.review.query", lookup)
    review = {"leagueId": "20250002", "topic": "hero", "hero": "525", "turn": 5}
    question["messages"] = [{"role": "user", "content": "2025 夏季赛鲁班大师一抢", "position": {"game": 1, "turn": 1}},
                            {"role": "assistant", "content": "【赛事复盘 · 2026年总】7/11", "review": review},
                            {"role": "user", "content": "那上一届呢？"}]

    def respond(n, payload):
        assert "7/11" not in str(payload["input"])
        if n == 1:
            assert [spec["name"] for spec in payload["tools"]] == ["get_hero_stats"]
            return [function_item(name="get_hero_stats", arguments=json.dumps({"hero": None, "turn": None}))]
        return [assistant_message(json.dumps({"callId": "call_synthetic", "indices": []}))]

    sdk_scenario(monkeypatch, respond)
    result = client.post("/api/ai/chat", json=question)
    assert result.json() == {"reply": "合成缺失报告"}
    assert calls == [("20250002", "hero", {"hero": "525", "turn": 5, "relative": "previous", "anchor": "20250002",
                                         "draws": 0, "defer": True})]


def test_replay_discards_previous_event_exchange_and_rejects_invalid_scope(client, question, monkeypatch):
    review = {"leagueId": "20250002", "topic": "hero", "hero": "525", "turn": 5}
    question["context"]["bpReference"] = {"decisionDate": "2026-10-10", "leagueId": "20260004"}
    question["messages"] = [{"role": "user", "content": "合成旧问题 7/11", "position": {"game": 1, "turn": 1}},
                            {"role": "assistant", "content": "合成旧答案 8/12", "review": review},
                            {"role": "user", "content": "本手推荐谁？"}]

    def respond(n, payload):
        assert not payload.get("tools")
        assert all(marker not in str(payload["input"]) for marker in ("7/11", "8/12", "20250002"))
        return [assistant_message("合成本手建议")]

    sdk_scenario(monkeypatch, respond)
    assert client.post("/api/ai/chat", json=question).json() == {"reply": "合成本手建议"}
    for change in [{"turn": 18}, {"topic": "team"}, {"leagueId": "年总"}, {"facts": []}]:
        question["messages"][1]["review"] = {**review, **change}
        assert client.post("/api/ai/chat", json=question).status_code == 422
    question["messages"] = [{"role": "user", "content": "合成问题", "review": review}]
    assert client.post("/api/ai/chat", json=question).status_code == 422
