"""传入独立模型连接走真实采集路径，用 MockTransport 截断全部外发请求。"""

import asyncio
import json

import httpx

from bpmind.model.connection import ModelConnection
from eval.agent import runner
from eval.agent.cases import load
from eval.agent.mock import Simulator
from eval.agent.trace import Budget, ObservedConnection


def _collect(monkeypatch, budget, mutate):
    case = next(c for c in load("synthetic", "live") if c.id == "synthetic-all")
    simulator = Simulator(case.turns[0])
    source = ModelConnection("openai", "offline", "private-auth", "https://offline.invalid/v1")

    def endpoint(request):
        assert request.headers["authorization"] == "Bearer private-auth"
        body = simulator(request).json()
        mutate(body, simulator.number)
        return httpx.Response(200, json=body)

    def connect(connection, capture):
        assert connection is source
        return ObservedConnection(source, capture, httpx.MockTransport(endpoint))

    monkeypatch.setattr(runner, "ObservedConnection", connect)
    obs, = asyncio.run(runner.run_case(case, budget, source))
    assert budget.used == simulator.number == len(obs.calls)
    return obs


def test_budget_stops_before_second_http_request(monkeypatch):
    budget = Budget(1)
    obs = _collect(monkeypatch, budget, lambda *_: None)
    assert budget.used == 1 and budget.blocked and obs.status == "budget"
    assert len(obs.executions) == 1 and not obs.answered


def test_usage_and_redacted_trace(monkeypatch):
    def mutate(body, number):
        if number == 1:
            body["usage"] = {"input_tokens": 11, "output_tokens": 3, "total_tokens": 14}
        else:
            body["output"][0]["content"][0]["text"] = "private-answer"

    obs = _collect(monkeypatch, Budget(2), mutate)
    assert obs.status == "invalid" and [c.tokens for c in obs.calls] == [14, None]
    assert not any(key in obs.model_dump_json() for key in ("private-", "call_mock_", "offline.invalid", "合成甲"))


def test_unknown_model_fields_never_persist(monkeypatch):
    def mutate(body, number):
        body["output"][0].update(name="private-tool", call_id="private-id",
                                 arguments=json.dumps({"lane": "private-value", "private-field": 1}))

    obs = _collect(monkeypatch, Budget(2), mutate)
    assert obs.status == "invalid" and not obs.executions
    attempt, = obs.calls[0].attempts
    assert attempt.name == "<未知工具>" and attempt.args["unexpected"]
    assert "private-" not in obs.model_dump_json()
