"""合成失误通过真实 Agent 图和模拟模型传输层，不使用线上凭据。"""

import json
import sqlite3

import pytest

from backend.tests.test_coach import (
    assistant_message, client, function_item, offline_environment, question, sdk_scenario,
)
from backend.tests.test_stream import ACCEPT, PATH, verified
from bpmind.history.tournament import EntityNotFound
from bpmind.schemas import AnalyticsEvidence, AnalyticsFact

LANES = "get_hero_lane_stats"
PARAMS = {"hero": "墨子", "league": "20260003", "start": "2026-06-01", "end": "2026-09-30"}
ROW = {"position_name": "游走", "appearances": 6, "known_appearances": 6,
       "total_appearances": 6, "repeated_lane_appearances": 0}


def call(name, params, n):
    return function_item(name=name, arguments=json.dumps(params), id=f"fc_{n}", call_id=f"call_{n}")


def outputs(payload):
    return [item for item in payload["input"] if item.get("type") == "function_call_output"]


@pytest.fixture
def lanes(question):
    question["messages"][0]["content"] = "历史上墨子在20260003的分路分布如何？"
    return question


@pytest.mark.parametrize("fault, fields", [("dates", ["end", "start"]), ("format", ["start"]), ("no_match", ["hero"])])
def test_lanes_recover_only_the_failed_fields(client, lanes, monkeypatch, fault, fields):
    lanes["messages"][0]["content"] += "限 2026-06-01 至 2026-09-30。"
    queried = []

    def query(**kwargs):
        queried.append(kwargs)
        return [ROW] if kwargs["hero_name"] == "墨子" else []

    def respond(n, payload):
        if n == 1:
            wrong = {
                "dates": dict(PARAMS, start=PARAMS["end"], end=PARAMS["start"]),
                "format": dict(PARAMS, start="2026/06/01"),
                "no_match": dict(PARAMS, hero="墨仔"),
            }[fault]
            return [call(LANES, wrong, n)]
        if n == 2:
            assert payload["tool_choice"] == "required"
            assert [tool["name"] for tool in payload["tools"]] == [LANES]
            feedback, = outputs(payload)
            assert feedback["call_id"] == "call_1"
            error = json.loads(feedback["output"])
            assert error["fields"] == fields
            return [call(LANES, PARAMS, n)]
        assert n == 3 and not payload.get("tools")
        assert outputs(payload)[-1]["call_id"] == "call_2"
        return [assistant_message("模型伪造的 99 次")]

    monkeypatch.setattr("bpmind.tools.hero_lane_stats.query_hero_lanes", query)
    requests = sdk_scenario(monkeypatch, respond)
    response = client.post(PATH, headers=ACCEPT, json=lanes)
    last = verified(list(map(json.loads, response.iter_lines())))
    assert len(requests) == 3 and last["trace"]["budget"]["requests"] == 0
    assert last["trace"]["status"] == "ok"
    assert "游走 6 次" in last["answer"]["reply"] and "99" not in last["answer"]["reply"]
    step, = [s for s in last["trace"]["steps"] if s["step"] == "repair"]
    assert step["reason"] == ("no_match" if fault == "no_match" else "invalid_arguments")
    assert [q["hero_name"] for q in queried] == (["墨仔", "墨子"] if fault == "no_match" else ["墨子"])


def test_second_miss_returns_local_clarification(client, lanes, monkeypatch):
    queried = []
    monkeypatch.setattr("bpmind.tools.hero_lane_stats.query_hero_lanes", lambda **kw: queried.append(kw) or [])
    requests = sdk_scenario(monkeypatch, lambda n, _: [call(LANES, dict(PARAMS, hero="墨仔" if n == 1 else "墨子"), n)])
    response = client.post(PATH, headers=ACCEPT, json=lanes)
    last = verified(list(map(json.loads, response.iter_lines())))
    assert "仍无匹配记录" in last["answer"]["reply"]
    assert last["trace"]["status"] == "clarify"
    assert len(requests) == len(queried) == 2


def test_second_invalid_parameter_stops_before_execution(client, question, monkeypatch):
    question["messages"][0]["content"] = "请调用候选工具核对，本手能禁哪些游走？"
    monkeypatch.setattr("bpmind.agent.bindings.lookup", lambda *_: pytest.fail("不应执行无效调用"))
    requests = sdk_scenario(monkeypatch, lambda n, _: [
        call("list_legal_heroes", {"lane": "辅助" if n == 1 else "辅助位"}, n)
    ])
    response = client.post(PATH, json=question)
    assert response.status_code == 502 and len(requests) == 2


def test_mixed_question_reserves_draft_request(client, question, monkeypatch):
    question["messages"][0]["content"] = "2026年总盾山和钟馗交手如何？本手推荐谁？"
    requests = sdk_scenario(monkeypatch, lambda n, _: [
        call("get_hero_relations", {"trigger": "盾山", "candidate": "钟馗", "context": "enemy", "turn": 18}, n)
    ])
    response = client.post(PATH, json=question)
    assert response.status_code == 502 and len(requests) == 1


@pytest.mark.parametrize("attempt", ["switch", "widen", "replace", "partial_id", "repeat", "reused_id", "direct", "parallel"])
def test_repair_cannot_change_scope_or_skip_revalidation(client, lanes, monkeypatch, attempt):
    queried = []

    def respond(n, payload):
        assert n <= 2
        wrong = dict(PARAMS, hero="墨仔")
        if n == 1:
            return [call(LANES, wrong, n)]
        corrected = call(LANES, PARAMS, n)
        return {
            "switch": [call("get_bp_relations", {"hero": "墨子", "turn": None}, n)],
            "widen": [call(LANES, dict(PARAMS, league=None), n)],
            "replace": [call(LANES, dict(PARAMS, hero="其他英雄"), n)],
            "partial_id": [call(LANES, dict(PARAMS, hero="600"), n)],
            "repeat": [call(LANES, wrong, n)],
            "reused_id": [call(LANES, PARAMS, 1)],
            "direct": [assistant_message("绕过校验")],
            "parallel": [corrected, call(LANES, PARAMS, n + 1)],
        }[attempt]

    monkeypatch.setattr("bpmind.tools.hero_lane_stats.query_hero_lanes", lambda **kw: queried.append(kw) or [])
    requests = sdk_scenario(monkeypatch, respond)
    response = client.post(PATH, json=lanes)
    assert response.status_code == 502 and len(requests) == 2
    assert len(queried) == 1


@pytest.mark.parametrize("stale", [False, True])
def test_repaired_citation_must_reference_the_second_call(client, question, monkeypatch, stale):
    question["messages"][0]["content"] = "请调用候选工具核对，本手能禁哪些游走？"

    def respond(n, payload):
        if n <= 2:
            return [call("list_legal_heroes", {"lane": "辅助" if n == 1 else "游走"}, n)]
        assert n == 3 and not payload.get("tools")
        return [assistant_message(json.dumps({"callId": "call_1" if stale else "call_2", "exampleHeroId": "101"}))]

    requests = sdk_scenario(monkeypatch, respond)
    response = client.post(PATH, json=question)
    assert len(requests) == 3
    if stale:
        assert response.status_code == 502
    else:
        assert response.json()["evidence"]["callId"] == "call_2"


@pytest.mark.parametrize("failure, reads, status", [("once", 2, 200), ("locked", 2, 503), ("denied", 1, 503)])
def test_storage_retry_stays_local(client, lanes, monkeypatch, failure, reads, status):
    queries = []

    def query(**kwargs):
        queries.append(kwargs)
        if failure == "denied":
            raise PermissionError("private-database")
        if failure == "locked" or len(queries) == 1:
            raise sqlite3.OperationalError("database is locked")
        return [ROW]

    def respond(n, payload):
        if n == 1:
            return [call(LANES, PARAMS, n)]
        assert not payload.get("tools")
        return [assistant_message("根据记录回答")]

    monkeypatch.setattr("bpmind.tools.hero_lane_stats.query_hero_lanes", query)
    requests = sdk_scenario(monkeypatch, respond)
    response = client.post(PATH, json=lanes)
    assert response.status_code == status
    assert len(queries) == reads and queries == [queries[0]] * reads
    assert len(requests) == (2 if status == 200 else 1)
    assert "private-database" not in response.text


def test_review_repairs_an_unknown_name_without_exposing_other_tools(client, question, monkeypatch):
    question["messages"][0]["content"] = "2026年总盾山和钟馗交手如何？"
    queried = []

    def query(call_id, league, topic, **args):
        queried.append((league, topic, args["trigger"]))
        if args["trigger"] != "盾山":
            raise EntityNotFound("private-lookup", args["trigger"])
        return AnalyticsEvidence(callId=call_id, leagueId="20260004", league="合成年总", sourceVersion="合成",
                                 facts=[AnalyticsFact(label="合成交手", value="7/11")], notes=[])

    def respond(n, payload):
        assert "private-lookup" not in str(payload)
        if n == 2:
            assert [t["name"] for t in payload["tools"]] == ["get_hero_relations"]
        if n <= 2:
            return [call("get_hero_relations", {"trigger": "盾杉" if n == 1 else "盾山", "candidate": "钟馗",
                                                "context": "enemy", "turn": 6}, n)]
        assert not payload.get("tools")
        return [assistant_message(json.dumps({"callId": "call_2", "indices": [0]}))]

    monkeypatch.setattr("bpmind.agent.review.query", query)
    requests = sdk_scenario(monkeypatch, respond)
    response = client.post(PATH, json=question)
    assert len(requests) == 3 and response.json()["analyticsEvidence"]["callId"] == "call_2"
    assert queried == [("2026年总", "relations", name) for name in ("盾杉", "盾山")]
