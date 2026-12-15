"""脚本只控制模拟模型，引用和样本数必须取自实际工具输出。"""

import json

import httpx
import pytest

from eval.agent.cases.synthetic import cases
from eval.agent.mock import Simulator


def _turn(name):
    return next(c.turns[0] for c in cases() if c.id == f"synthetic-{name}")


def _post(client, items):
    return client.post("/responses", json={"model": "offline", "input": items})


def _reply(turn, result):
    with httpx.Client(transport=httpx.MockTransport(Simulator(turn)), base_url="https://offline.invalid") as client:
        query, = _post(client, []).json()["output"]
        assert query["name"] == turn.tool
        assert json.loads(query["arguments"]) == turn.args
        output = json.dumps(result) if isinstance(result, dict) else result
        item = {"type": "function_call_output", "output": output, "call_id": "this_request"}
        answer, = _post(client, [item]).json()["output"]
        return answer["content"][0]["text"]


def test_synthetic_cases_have_distinct_live_prompts_and_changed_state():
    suite = cases()
    assert len({c.id for c in suite}) == len(suite)
    live = [t for case in suite for t in case.turns if not t.fault]
    assert len({t.question for t in live}) == len(live)
    turns, = [c.turns for c in suite if len(c.turns) > 1]
    assert sum(t.route != "local" for t in turns) > 4
    assert turns[-1].context.history[-1].hero_id == turns[0].context.legal_heroes[0].id
    assert turns[-1].context.legal_heroes == turns[0].context.legal_heroes[1:]


@pytest.mark.parametrize("heroes, expected", [([], None), ([{"id": "888"}], "888")])
def test_reference_from_tool(heroes, expected):
    text = _reply(_turn("all"), {"heroes": heroes})
    assert json.loads(text) == {"exampleHeroId": expected, "callId": "this_request"}


def test_unavailable_review_and_changed_reference():
    turn = _turn("all").model_copy(update={
        "route": "review", "tool": "get_event_stats", "args": {}, "facts": {"系列赛": "54"},
    })
    facts = [{"label": "普通局", "value": "5"}, {"label": "系列赛", "value": "3"}]
    assert json.loads(_reply(turn, {"facts": facts})) == {"indices": [1], "callId": "this_request"}
    assert json.loads(_reply(turn, "无此赛事"))["indices"] == []
    relation = _turn("all").model_copy(update={"tool": "get_bp_relations", "reply": "30局。"})
    assert _reply(relation, {"games": 7}) == "7局。"


def test_mock_timeout_and_provider_error():
    with httpx.Client(transport=httpx.MockTransport(Simulator(_turn("timeout"))), base_url="https://offline.invalid") as client:
        with pytest.raises(httpx.ReadTimeout):
            _post(client, [])
    with httpx.Client(transport=httpx.MockTransport(Simulator(_turn("provider"))), base_url="https://offline.invalid") as client:
        assert _post(client, []).status_code == 429
