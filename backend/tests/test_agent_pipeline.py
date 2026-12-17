"""模拟服务商的响应，核对线上入口的意图、规划和部分交付。"""

import json
import sqlite3

import httpx
import pytest

from backend.tests.test_coach import (
    assistant_message, client, offline_environment, question, sdk_scenario,
)
from backend.tests.test_stream import ACCEPT, PATH, verified
from backend.tests.test_tool_recovery import LANES, PARAMS, ROW, call, lanes, outputs
from bpmind.schemas import AnalyticsEvidence, AnalyticsFact


@pytest.mark.parametrize("field,wrong", [("hero", "盾山"), ("hero", "509"), ("league", "20260004")])
def test_valid_but_unrelated_parameters_never_reach_storage(client, lanes, monkeypatch, field, wrong):
    reads = []

    def respond(n, payload):
        if n == 1:
            return [call(LANES, {**PARAMS, field: wrong}, n)]
        if n == 2:
            error = json.loads(outputs(payload)[0]["output"])
            assert error["error"] == "intent_mismatch" and error["fields"] == [field]
            return [call(LANES, PARAMS, n)]
        return [assistant_message("结果")]

    monkeypatch.setattr("bpmind.tools.hero_lane_stats.query_hero_lanes", lambda **kw: reads.append(kw) or [ROW])
    sdk_scenario(monkeypatch, respond)
    response = client.post(PATH, json=lanes)
    assert "墨子" in response.json()["reply"]
    assert len(reads) == 1 and reads[0]["hero_name"] == "墨子" and reads[0]["league_id"] == "20260003"


def test_mixed_draft_failure_preserves_review(client, question, monkeypatch):
    question["messages"][0]["content"] = "2026年总盾山和钟馗交手如何？本手推荐谁？"

    def query(call_id, *args, **kwargs):
        return AnalyticsEvidence(callId=call_id, leagueId="20260004", league="合成年总", sourceVersion="合成",
                                 facts=[AnalyticsFact(label="合成交手", value="7/11")], notes=[])

    def respond(n, payload):
        if n == 1:
            return [call("get_hero_relations", dict(trigger="盾山", candidate="钟馗", context="enemy", turn=6), n)]
        if n == 2:
            return [assistant_message(json.dumps({"callId": "call_1", "indices": [0]}))]
        assert "7/11" not in str(payload)
        raise httpx.ReadTimeout("private-upstream-error")

    monkeypatch.setattr("bpmind.agent.review.query", query)
    requests = sdk_scenario(monkeypatch, respond)
    result = verified(list(map(json.loads, client.post(PATH, headers=ACCEPT, json=question).iter_lines())))
    assert len(requests) == 3 and result["trace"]["status"] == "partial"
    assert "7/11" in result["answer"]["reply"] and "本地方案" in result["answer"]["reply"]
    assert result["answer"]["analyticsEvidence"]["callId"] == "call_1"
    assert "private-upstream-error" not in str(result)


def test_comparison_and_follow_up_requery_without_a_model(client, question):
    question["messages"][0]["content"] = "对比2026年总AG和狼队的打野英雄池"
    first = client.post(PATH, json=question).json()
    assert "成都AG" in first["reply"] and "重庆狼队" in first["reply"] and "打野" in first["reply"]
    assert set(first["comparison"]["ids"]) == {"10027", "10001"}
    question["messages"].extend([{"role": "assistant", "comparison": first["comparison"], "content": "伪造统计"},
                                 {"role": "user", "content": "上一届呢？"}])
    second = client.post(PATH, json=question).json()
    assert second["comparison"]["leagueId"] == "20250003" and "2025" in second["reply"]
    assert "伪造统计" not in second["reply"]
    question["context"]["bpReference"] = {"decisionDate": "2026-09-05", "leagueId": "20260003"}
    replay = client.post(PATH, json=question)
    assert "comparison" not in replay.json() and "2025" not in replay.text


@pytest.mark.parametrize("invalid", [False, True])
def test_model_plan_can_only_select_metrics(client, question, monkeypatch, invalid):
    question["messages"][0]["content"] = "比较2026年总墨子与盾山的整体表现"

    def plan(n, payload):
        assert n == 1 and not payload.get("tools") and "legalHeroes" not in str(payload)
        answer = {"metrics": ["蓝方可一抢时选用"]}
        if invalid:
            answer["league"] = "20250003"
        return [assistant_message(json.dumps(answer))]

    requests = sdk_scenario(monkeypatch, plan)
    result = client.post(PATH, json=question).json()
    assert len(requests) == 1 and "2025" not in result["reply"]
    assert result["comparison"]["metrics"] == (["普通局胜率", "普通局 BP 率"] if invalid else ["蓝方可一抢时选用"])
    assert result["reply"].count(result["comparison"]["metrics"][0]) == 2


def test_missing_subquery_preserves_other_results(client, question, monkeypatch):
    from bpmind.services import research
    real = research.query

    def interrupted(*args, **kwargs):
        if kwargs["hero"] == "108":
            raise sqlite3.OperationalError("private-source")
        return real(*args, **kwargs)

    monkeypatch.setattr(research, "query", interrupted)
    question["messages"][0]["content"] = "对比2026年总墨子和盾山的胜率"
    response = client.post(PATH, json=question, headers=ACCEPT)
    result = verified(list(map(json.loads, response.iter_lines())))
    assert result["trace"]["status"] == "partial"
    assert "墨子 · 未取得" in result["answer"]["reply"] and "盾山\n普通局胜率" in result["answer"]["reply"]
    assert "private-source" not in response.text


def test_mismatched_metric_uses_verified_row(client, question, monkeypatch):
    question["messages"][0]["content"] = "2026年总盾山的普通局胜率是多少？"

    def respond(n, payload):
        if n == 1:
            return [call("get_hero_stats", {"hero": "盾山", "turn": None}, n)]
        return [assistant_message(json.dumps({"callId": "call_1", "indices": [0]}))]

    sdk_scenario(monkeypatch, respond)
    result = client.post(PATH, json=question).json()
    assert "盾山 普通局胜率" in result["reply"] and "BP 率" not in result["reply"]


@pytest.mark.parametrize("text,expected", [
    ("S41盾山二技能怎么改的？", "托举期间"),
    ("S43元歌被动有什么调整？", "随英雄等级成长"),
    ("S41元歌被动有什么调整？", "定时"),
    ("S42盾山技能", "没有可核对"),
    ("S43廉颇被动", "未收录"),
    ("盾山大招", "请指定"),
])
def test_versioned_local_knowledge(client, question, text, expected):
    question["messages"][0]["content"] = text
    result = client.post(PATH, json=question).json()
    assert expected in result["reply"]


def test_patch_cutoff_and_inference_separation(client, question, monkeypatch):
    question["messages"][0]["content"] = "S41盾山二技能怎么用"
    requests = sdk_scenario(monkeypatch, lambda *_: [assistant_message("托举队友时优先调整站位。")])
    question["context"]["bpReference"] = {"decisionDate": "2025-09-25"}
    assert "没有可核对" in client.post(PATH, json=question).json()["reply"] and not requests
    del question["context"]["bpReference"]
    answer = client.post(PATH, json=question).json()["reply"]
    assert "taptap.cn" in answer and "【战术推断】" in answer
    assert len(requests) == 1 and "托举期间" in str(requests[0]) and "legalHeroes" not in str(requests[0])


def test_model_profile_only_changes_the_verified_adaptive_route():
    from bpmind.model.connection import ModelConnection
    from bpmind.schemas import ReviewRoute
    from bpmind.services.review_policy import FLASH, apply_profile

    route = ReviewRoute(turn=1, strategy="adaptive", execution="dual", reason="合成")
    cfg = ModelConnection("qwen", FLASH, "offline-only")
    assert apply_profile(route, cfg).execution == "single"
    assert apply_profile(route.model_copy(update={"strategy": "dual"}), cfg).execution == "dual"
    assert apply_profile(route.model_copy(update={"turn": 6}), cfg).execution == "dual"
    assert apply_profile(route, ModelConnection("openai", FLASH, "offline-only")) == route


def test_wrong_actor_and_direction_are_corrected_together(client, question, monkeypatch):
    question["messages"][0]["content"] = "2026年总对方选出盾山时，钟馗对阵盾山的普通局胜率是多少？"
    seen = []

    def query(call_id, league, topic, **args):
        seen.append((args["trigger"], args["candidate"], args["context"]))
        return AnalyticsEvidence(callId=call_id, leagueId="20260004", league="合成年总", sourceVersion="合成",
                                 facts=[AnalyticsFact(label="合成交手", value="7/11")], notes=[])

    def respond(n, payload):
        if n == 1:
            return [call("get_hero_relations", dict(trigger="钟馗", candidate="盾山", context="own", turn=None), n)]
        if n == 2:
            assert json.loads(outputs(payload)[0]["output"])["fields"] == ["candidate", "context", "trigger"]
            return [call("get_hero_relations", dict(trigger="盾山", candidate="钟馗", context="enemy", turn=None), n)]
        return [assistant_message(json.dumps({"callId": "call_2", "indices": [0]}))]

    monkeypatch.setattr("bpmind.agent.review.query", query)
    sdk_scenario(monkeypatch, respond)
    result = client.post(PATH, json=question)
    assert result.status_code == 200 and seen == [("盾山", "钟馗", "enemy")]


def test_retry_only_sends_current_position(client, question, monkeypatch):
    question["messages"] = [
        {"role": "user", "content": "2026年总盾山和钟馗交手如何？本手推荐谁？"},
        {"role": "assistant", "content": "历史复盘 7/11"},
        {"role": "user", "content": "重试本手建议"},
    ]
    requests = sdk_scenario(monkeypatch, lambda *_: [assistant_message("本手建议：合成英雄")])
    assert client.post(PATH, json=question).status_code == 200
    assert len(requests) == 1 and not requests[0].get("tools")
    assert "7/11" not in str(requests[0]) and "2026年总" not in str(requests[0])
