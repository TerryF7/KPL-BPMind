"""合成会商。通过 HTTP 模拟供应商检查真实 SDK、并发、失败恢复和脱敏。"""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import AsyncOpenAI

from backend.tests.test_pair_evidence import request_at
from bpmind.agent import pair_review, review_choices, review_prompts, review_validation
from bpmind.agent.review_validation import RESPONSE_MODELS, RejectedOpinion, verify_opinion
from bpmind.api import app
from bpmind.draft.pair_review import prepare_review
from bpmind.schemas import PairFact
from bpmind.model import store
from bpmind.model.connection import ModelConnection
from bpmind.services import coach, telemetry

PATH = "/api/ai/chat"
LINK = {"X-BPMind-Connection": "synthetic-link"}
STREAM = {**LINK, "Accept": "application/x-ndjson"}


@pytest.fixture
def client(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("会商不得读取保存的连接或访问真实模型")

    monkeypatch.setattr(store, "load", unexpected)
    monkeypatch.setattr(ModelConnection, "client", unexpected)
    with TestClient(app, base_url="http://localhost") as session:
        yield session


def body(turn=18):
    return request_at(turn).model_dump(by_alias=True, exclude_none=True)


def choice(role, option="p1"):
    refs = [option + "_fit"] if role == "lineup" else [option + "_contest", option + "_last"]
    actions = (dict(setup="先清线", follow="转边压塔") if role == "lineup"
               else dict(enemy="英雄7", threat="绕后", counter="清线后控住侧翼"))
    return dict(optionId=option, refs=refs, focus="中路", **actions,
                risk="可能暴露意图", response="调整开团节奏")


@pytest.mark.parametrize("matchup", [("中路", "英雄7"), ("中路", "英雄6"), ("游走", "英雄7"), None])
def test_matchup_only_supports_the_exact_actors(matchup):
    request = request_at()
    prepared = prepare_review(request)
    option = prepared.options[0]
    option.facts.append(PairFact(id="p1_versus", role="opponent", text="合成交手背景"))
    option._matchup = matchup
    proposal = RESPONSE_MODELS["opponent"](**choice("opponent"))
    proposal.refs.append("p1_versus")
    opinion = verify_opinion(prepared, "opponent", proposal, [h.name for h in request.roster])
    direct = matchup == ("中路", "英雄7")
    assert opinion.refs == (proposal.refs if direct else ["p1_contest", "p1_last"])
    assert opinion.background_ref == (None if direct else "p1_versus")
    assert proposal.refs[-1] == option.facts[-1].id == "p1_versus"


@pytest.mark.parametrize("roles", [("lineup",), ("opponent",), ("lineup", "opponent")])
def test_model_projection_preserves_lane_mapping_and_scoped_evidence(roles):
    request = request_at()
    names = {h.id: h.name for h in request.roster}
    prepared = prepare_review(request)
    _, message = review_prompts.build_request(prepared, roles, names, concise=False, menu=False).messages
    data = json.loads(message.content)
    assert data["source"] == prepared.source
    for row, option in zip(data["options"], prepared.options, strict=True):
        assert list(row["lanes"].items()) == list(zip(option.lanes, [names[h] for h in option.hero_ids]))
        assert set(row) == {"id", "lanes", "facts"} and set(row["facts"]) == set(roles)
        for role in roles:
            assert row["facts"][role] == {f.id: f._brief for f in option.facts if f.role == role}


@pytest.mark.parametrize("model", RESPONSE_MODELS.values())
def test_schema_omits_only_display_titles(model):
    def untitled(value):
        if isinstance(value, dict):
            return {k: untitled(v) for k, v in value.items() if k != "title"}
        if isinstance(value, list):
            return [untitled(v) for v in value]
        return value

    assert review_prompts._schema(model) == untitled(model.model_json_schema())


@pytest.mark.parametrize("label", ["opponent", "combined"])
def test_opposing_subjects_only_use_confirmed_picks_without_leaking_between_requests(label):
    def allowed(turn):
        prepared = prepare_review(request_at(turn))
        schema = review_prompts._response_schema(label, prepared)
        obj = schema["$defs"]["_Opponent"] if label == "combined" else schema
        return obj["properties"]["enemy"]["anyOf"][0]["enum"]

    late = allowed(18)
    assert allowed(6) == ["英雄5"]
    assert allowed(8) == ["英雄6", "英雄7"]
    assert late == ["英雄6", "英雄7", "英雄10", "英雄17"]
    assert "_enemies" not in prepare_review(request_at()).model_dump_json()


@pytest.mark.parametrize("turn", [6, 8, 18])
def test_combined_and_parallel_schemas_agree_on_available_choices(turn):
    prepared = prepare_review(request_at(turn))
    combined = review_prompts._response_schema("combined", prepared)
    for role in ("lineup", "opponent"):
        schema = review_prompts._response_schema(role, prepared)
        assert schema == combined["$defs"][RESPONSE_MODELS[role].__name__]
        props = schema["properties"]
        assert props["optionId"]["anyOf"][0]["enum"] == [o.id for o in prepared.options]
        assert set(props["focus"]["anyOf"][0]["enum"]) == {lane for o in prepared.options for lane in o.lanes}
        assert list(props)[-2:] == ["risk", "response"]
        assert ("enemy" in props) == (role == "opponent")


def provider(monkeypatch, handle, model="synthetic-model"):
    source = ModelConnection("openai", model, "synthetic-key", "https://private.invalid/v1")
    calls = []

    def current(expected):
        assert expected == "synthetic-link"
        return store.SavedConnection(expected, source)

    async def endpoint(request):
        payload = json.loads(request.content)
        assert payload["max_output_tokens"] == 2000
        assert "reasoning" not in payload
        assert not payload.get("tools") and not payload["store"]
        role = {"PairLineup": "lineup", "PairOpponent": "opponent"}[payload["text"]["format"]["name"]]
        assert len(payload["input"]) == 2
        snapshot = json.loads(payload["input"][-1]["content"])
        assert set(snapshot) == {"source", "options"}
        assert len(snapshot["options"]) >= 2
        fields = payload["text"]["format"]["schema"]["properties"]
        assert ("setup" in fields and "follow" in fields) == (role == "lineup")
        assert ("threat" in fields and "counter" in fields) == (role == "opponent")
        for option in snapshot["options"]:
            assert set(option["facts"]) == {role} and option["facts"][role]
        calls.append(role)
        result = await handle(role)
        if isinstance(result, httpx.Response):
            return result
        return httpx.Response(200, json={
            "object": "response", "status": "completed", "id": "synthetic-response",
            "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            "output": [{"id": "msg_pair", "type": "message", "role": "assistant", "content": [
                {"type": "output_text", "text": json.dumps(result), "annotations": []},
            ]}],
        })

    def create(conn):
        http = httpx.AsyncClient(transport=httpx.MockTransport(endpoint))
        return AsyncOpenAI(api_key=conn.api_key, base_url=conn.endpoint, http_client=http, max_retries=0)

    monkeypatch.setattr(store, "current", current)
    monkeypatch.setattr(ModelConnection, "client", create)
    return calls


def stream(client, payload):
    response = client.post(PATH, json=payload, headers=STREAM)
    assert response.status_code == 200
    *progress, last = map(json.loads, response.iter_lines())
    assert last["type"] == "answer", last
    trace = last["trace"]
    assert trace["route"] == "draft_review"
    assert all(f["type"] == "progress" and f["traceId"] == trace["traceId"] for f in progress)
    assert [(f["step"], f["status"]) for f in progress] == [(s["step"], s["status"]) for s in trace["steps"]]
    logged = json.dumps([progress, trace], ensure_ascii=False)
    assert not any(word in logged for word in ["synthetic", "private", "英雄", "优先补位", "p1_"])
    return last["answer"]["pairReview"], trace


@pytest.mark.parametrize("turn", [6, 8, 18])
def test_explicit_local_review_has_no_model_or_chat_history(client, turn):
    data = body(turn)
    response = client.post(PATH, json=data, headers={**LINK, "X-BPMind-Local-Only": "1"})
    assert response.status_code == 200
    report = response.json()["pairReview"]
    assert report["status"] == "local" and not report["reviews"]
    assert all(len(o["heroIds"]) == 2 for o in report["options"])
    assert client.post(PATH, json=data).json() == response.json()
    assert client.post(PATH, json={**data, "messages": [{"role": "user", "content": "旧对话"}]}).status_code == 422


def test_empty_options_skip_connection(client):
    data = body()
    for hero in data["context"]["legalHeroes"]:
        hero["lanes"] = []
    result, trace = stream(client, data)
    assert result["status"] == "empty" and not result["options"]
    assert trace["budget"]["requests"] == 2


def test_stale_connection_cannot_use_new_credentials(client, monkeypatch):
    source = ModelConnection("openai", "synthetic-model", "synthetic-key")
    monkeypatch.setattr(store, "load", lambda: store.SavedConnection("new", source))
    answer = client.post(PATH, json=body(), headers=LINK).json()
    assert answer["pairReview"]["status"] == "local" and "刷新" in answer["reply"]


@pytest.mark.parametrize("agree", [True, False])
def test_parallel_roles_verified_and_merged_in_stable_order(client, monkeypatch, agree):
    ready = asyncio.Barrier(2)

    async def handle(role):
        await asyncio.wait_for(ready.wait(), 2)
        return choice(role, "p1" if agree or role == "lineup" else "p2")

    calls = provider(monkeypatch, handle)
    result, trace = stream(client, body())
    assert sorted(calls) == ["lineup", "opponent"]
    assert trace["budget"]["requests"] == 0 and trace["budget"]["tokens"] == 65536 - 30
    assert trace["status"] == "ok"
    assert result["status"] == ("agree" if agree else "disagree")
    assert [r["role"] for r in result["reviews"]] == ["lineup", "opponent"]
    facts = [f for option in result["options"] for f in option["facts"]]
    for review in result["reviews"]:
        step, = [s for s in trace["steps"] if s["step"] == review["role"] and s["status"] == "ok"]
        assert [facts[i]["id"] for i in step["refs"]] == review["refs"]
        assert review["optionId"] in {"p1", "p2"}
    answer = client.post(PATH, json=body(), headers=LINK).json()
    assert answer["pairReview"] == result
    assert result["reviews"][0]["judgment"] == "中路先清线，游走转边压塔"
    assert result["reviews"][1]["judgment"] == "对方英雄7可能绕后，我方中路清线后控住侧翼"
    if not agree:
        comparison = result["reviews"][1]["comparison"]
        assert "红方末选合法英雄均为" in comparison
        assert "英雄101" in comparison and "英雄103" in comparison
        assert "双方都选英雄102" in answer["reply"]
        assert "英雄101" in answer["reply"] and "英雄103" in answer["reply"]


def test_background_matchup_stays_out_of_direct_trace_citations(client, monkeypatch):
    def prepared(request):
        result = prepare_review(request)
        option = result.options[0]
        option.facts.append(PairFact(id="p1_versus", role="opponent", text="英雄101后选对阵英雄6的记录"))
        option._matchup = ("中路", "英雄6")
        return result

    async def handle(role):
        proposal = choice(role)
        if role == "opponent":
            proposal["refs"].append("p1_versus")
        return proposal

    monkeypatch.setattr(coach, "prepare_review", prepared)
    calls = provider(monkeypatch, handle)
    result, trace = stream(client, body())
    assert sorted(calls) == ["lineup", "opponent"]
    assert result["status"] == "agree" and trace["status"] == "ok"
    opinion = result["reviews"][1]
    assert opinion["backgroundRef"] == "p1_versus" and opinion["refs"] == ["p1_contest", "p1_last"]
    step, = [s for s in trace["steps"] if s["step"] == "opponent" and s["status"] == "ok"]
    facts = [f["id"] for option in result["options"] for f in option["facts"]]
    assert [facts[i] for i in step["refs"]] == opinion["refs"]


@pytest.mark.parametrize("fault", [
    {"optionId": "p0"}, {"refs": ["p2_contest"]}, {"refs": ["p1_fit"]}, {"refs": ["invented"]},
    {"refs": []}, {"refs": ["p1_contest", "p1_contest"]}, {"heroIds": ["101", "103"]},
    {"risk": "先开团\n再撤退"}, {"threat": "胜率提升"}, {"risk": "必然克制"}, {"response": "拿英雄103"}, {"threat": "打了十场"},
    {"optionId": None, "refs": [], "threat": "", "risk": "", "response": ""},
    {"threat": "拿到优先权有百分之九十概率获胜"}, {"risk": "百分之百克制对手"},
    {"refs": ["p1_contest"]}, {"refs": ["p1_last"]},
    "timeout", "unavailable", "truncated", "output_limit", "refusal", "null_output", "missing_content", "tool_call",
])
def test_single_bad_role_keeps_checked_opinion(client, monkeypatch, fault):
    async def handle(role):
        if role == "lineup":
            return choice(role)
        if fault == "timeout":
            await asyncio.sleep(4)
        if fault == "unavailable":
            return httpx.Response(429, json={"error": {"message": "private"}})
        if fault == "output_limit":
            return httpx.Response(200, json={"object": "response", "status": "incomplete",
                                            "incomplete_details": {"reason": "max_output_tokens"}, "output": []})
        if fault == "truncated":
            return httpx.Response(200, json={"object": "response", "status": "incomplete", "output": []})
        if fault in ("null_output", "missing_content", "tool_call"):
            outputs = {"null_output": None, "missing_content": [{"type": "message", "role": "assistant"}],
                       "tool_call": [{"type": "function_call", "call_id": "bad", "name": "tool", "arguments": "{}"}]}
            return httpx.Response(200, json={"object": "response", "status": "completed", "output": outputs[fault]})
        if fault == "refusal":
            return httpx.Response(200, json={"object": "response", "status": "completed", "output": [
                {"id": "r", "type": "message", "role": "assistant",
                 "content": [{"type": "refusal", "refusal": "private"}]}]})
        return choice(role) | fault

    if fault == "timeout":
        monkeypatch.setattr(pair_review, "ROLE_TIMEOUT", .25)
    calls = provider(monkeypatch, handle)
    result, trace = stream(client, body())
    assert len(calls) == 2 and trace["status"] == result["status"] == "partial"
    assert [r["role"] for r in result["reviews"]] == ["lineup"]
    assert "private" not in json.dumps(result)
    step, = [s for s in trace["steps"] if s["step"] == "opponent" and s["status"] == "partial"]
    if isinstance(fault, str):
        expected = {"timeout": "deadline", "unavailable": "model_error", "truncated": "incomplete_reply",
                    "refusal": "refusal", "tool_call": "invalid_call", "output_limit": "output_limit"}
        reason = expected.get(fault, "invalid_format")
    elif "heroIds" in fault:
        reason = "invalid_format"
    elif fault.get("optionId", "") is None:
        reason = "abstain"
    elif fault.get("refs") in (["p1_contest"], ["p1_last"]):
        reason = "missing_reference"
    elif "refs" in fault or "optionId" in fault:
        reason = "invalid_reference"
    else:
        reason = {"必然克制": "certainty_claim", "拿英雄103": "hero_mention",
                  "先开团\n再撤退": "multiline"}.get(next(iter(fault.values())), "numeric_claim")
    assert step["reason"] == reason


def test_hero_name_filter_distinguishes_common_word(client, monkeypatch):
    async def handle(role):
        return choice(role) | {"risk": "可能影响开团" if role == "lineup" else "对手可能抢影"}

    provider(monkeypatch, handle)
    data = body()
    for hero in [*data["roster"], *data["context"]["legalHeroes"]]:
        if hero["id"] == "104":
            hero["name"] = "影"
    result, _ = stream(client, data)
    assert result["status"] == "partial"
    assert [r["role"] for r in result["reviews"]] == ["lineup"]


def test_both_invalid_and_budget_exhaustion(client, monkeypatch):
    async def handle(role):
        return choice(role) | {"refs": ["fake"]}

    calls = provider(monkeypatch, handle)
    result, trace = stream(client, body())
    assert result["status"] == "local" and not result["reviews"] and trace["status"] == "partial"
    assert len(calls) == 2
    monkeypatch.setitem(telemetry.LIMITS, "requests", 0)
    result, trace = stream(client, body())
    assert len(calls) == 2 and result["status"] == "local"
    assert sum(s["reason"] == "budget" for s in trace["steps"]) == 2


def test_cancellation_reaches_both_branches(monkeypatch):
    async def run():
        ready = asyncio.Barrier(3)
        cancelled = []

        async def handle(role):
            await ready.wait()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.append(role)

        provider(monkeypatch, handle)
        task = asyncio.create_task(coach.consult(request_at(), lambda: store.current("synthetic-link").connection))
        await asyncio.wait_for(ready.wait(), 3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert sorted(cancelled) == ["lineup", "opponent"]
    asyncio.run(run())


@pytest.mark.parametrize("turn", [6, 8])
def test_early_contest_requires_no_last_pick_reference(client, monkeypatch, turn):
    async def handle(role):
        result = choice(role)
        if role == "opponent":
            result["refs"] = ["p1_contest"]
            result["enemy"] = "英雄5" if turn == 6 else "英雄7"
        return result

    provider(monkeypatch, handle)
    result, _ = stream(client, body(turn))
    assert result["status"] == "agree"


@pytest.mark.parametrize("role,required", [("lineup", "p1_fit"), ("opponent", "p1_contest")])
def test_menu_cannot_offer_missing_or_cross_role_evidence(role, required):
    prepared = prepare_review(request_at())
    first = prepared.options[0]
    first.facts = [fact for fact in first.facts if fact.id != required]
    other = "opponent" if role == "lineup" else "lineup"
    first.facts.append(PairFact(id=required, role=other, text="其他角色的依据"))
    menu = review_choices.fields(prepared, role)["basis"]
    assert not any(basis.startswith("p1|") for basis in menu)
    assert any(basis.startswith("p2|") for basis in menu)
    assert "弃权" in menu


def test_lineup_cannot_replace_fit_with_history():
    prepared = prepare_review(request_at())
    prepared.options[0].facts.append(PairFact(id="p1_duo", role="lineup", text="合成共现"))
    response = RESPONSE_MODELS["lineup"](**(choice("lineup") | {"refs": ["p1_duo"]}))
    with pytest.raises(RejectedOpinion, match="missing_reference"):
        verify_opinion(prepared, "lineup", response, ())


@pytest.mark.parametrize("field,claim", [
    ("threat", "争抢持平，优先开团"),
    ("risk", "本队有该位使用记录"),
    ("response", "较另两组多争一处对方空位"),
    ("threat", "两位选手有同队磨合经历"),
    ("response", "后续补位选前排"),
])
def test_unverified_comparison_or_late_pick_is_removed(client, monkeypatch, field, claim):
    async def handle(role):
        return choice(role) | ({field: claim} if role == "opponent" else {})

    provider(monkeypatch, handle, "gpt-6-luna")
    result, trace = stream(client, body())
    assert result["status"] == "partial"
    assert [s["reason"] for s in trace["steps"] if s["step"] == "opponent" and s["reason"]] == [
        "pick_stage" if claim == "后续补位选前排" else "stat_restatement"]
    assert claim not in json.dumps(result, ensure_ascii=False)


def test_server_comparison_keeps_unknowns_and_preserves_citations(client, monkeypatch):
    async def handle(role):
        return choice(role)

    provider(monkeypatch, handle)
    data = body()
    data["context"]["history"][5]["lanes"] = []
    result, _ = stream(client, data)
    lineup, opponent = result["reviews"]
    assert not lineup.get("comparison")
    assert "争抢人数 未知" in opponent["comparison"] and "主分路可补位人数 未知" in opponent["comparison"]
    assert opponent["refs"] == choice("opponent")["refs"]


def test_tactical_claim_must_match_lane_and_known_pool():
    option = prepare_review(request_at()).options[0]

    def conflict(text):
        return review_validation._claim_error(text, option, "opponent", True)

    option._contest_lanes = None
    assert conflict("中路争抢，边路未知")
    assert not conflict("争抢未知")
    option._contest_lanes = frozenset()
    assert not conflict("对抗路空位无需争抢")
    assert conflict("中路争抢")
    option._contest_lanes = frozenset({"游走"})
    assert not conflict("避开发育路争抢，游走位争抢压力较低")
    assert conflict("避开游走争抢")
    assert conflict("中路有争抢")
    assert conflict("己方中路仍空")
    assert conflict("边路可后选应对")
    assert not review_validation._claim_error("边路可后选应对", option, "opponent", False)
    option._last_fits = 0
    assert conflict("红方末选仍有适配空间")


@pytest.mark.parametrize("role,changes,reason", [
    ("lineup", {"focus": "发育路"}, "focus_conflict"),
    ("lineup", {"follow": "我方中路先清线"}, "actor_conflict"),
    ("lineup", {"setup": "中路"}, "invalid_format"),
    ("lineup", {"setup": "仍空，应提前支援"}, "lane_conflict"),
    ("lineup", {"follow": "本队 中路先清线"}, "actor_conflict"),
    ("lineup", {"follow": "拿英雄102"}, "hero_mention"),
    ("opponent", {"threat": "打野仍空"}, "lane_conflict"),
    ("opponent", {"threat": "敌方中路"}, "invalid_format"),
    ("opponent", {"threat": "己方打野绕后"}, "invalid_format"),
    ("opponent", {"enemy": "英雄5"}, "unconfirmed_enemy"),
    ("opponent", {"enemy": "英雄1"}, "unconfirmed_enemy"),
    ("opponent", {"enemy": "英雄101"}, "unconfirmed_enemy"),
    ("opponent", {"threat": "可能遭远程消耗"}, "passive_threat"),
    ("opponent", {"threat": "发育路可能被强开"}, "passive_threat"),
    ("lineup", {"setup": "利用齐五路适配先控河道"}, "stat_restatement"),
    ("opponent", {"counter": "对方中路先清线"}, "actor_conflict"),
    ("opponent", {"counter": "再补游走"}, "pick_stage"),
])
def test_action_slots_reject_wrong_lane_and_perspective(role, changes, reason):
    prepared = prepare_review(request_at())
    schema = RESPONSE_MODELS[role]
    proposal = schema(**(choice(role) | changes))
    with pytest.raises(RejectedOpinion, match=reason):
        verify_opinion(prepared, role, proposal, ["英雄102"])


def test_already_filled_lane_is_not_reported_vacant_before_lock():
    prepared = prepare_review(request_at(8))
    option = prepared.options[0]
    assert "打野" not in option.lanes
    assert review_validation._claim_error("我方打野仍空", option, "lineup", False) == "lane_conflict"
    assert review_validation._claim_error("对方发育路仍空", option, "opponent", False) is None
