"""传入独立模型连接走真实采集路径，用 MockTransport 截断全部外发请求。"""

import asyncio
import json
import sqlite3

import httpx
import pytest

from bpmind.model.connection import ModelConnection
from eval.agent import runner
from eval.agent.cases import load
from eval.agent.metrics.efficiency import evaluate
from eval.agent.mock import Simulator
from eval.agent.scoring import score
from eval.agent.trace import Budget, ObservedConnection, token_usage


def _collect(monkeypatch, budget, mutate, case=None):
    case = case or next(c for c in load("synthetic", "live") if c.id == "synthetic-all")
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


def test_scoring_requires_a_verified_correction_and_counts_every_request(monkeypatch):
    def mutate(body, number):
        if number == 1:
            body["output"][0]["arguments"] = json.dumps({"lane": "辅助"})

    case = next(c for c in load("synthetic", "live") if c.id == "synthetic-all")
    obs = _collect(monkeypatch, Budget(case.turns[0].max_calls), mutate)
    result = score(case, obs)
    assert result.metrics["calls"] == 3
    assert result.metrics["success"], result.failures
    assert result.metrics["first_query"] is False and result.metrics["recovered"] is True
    assert obs.citation == obs.calls[1].attempts[0].call_id
    assert len(obs.calls) == 3 and len(obs.executions) == 1
    obs.calls[1].tools.append("get_hero_lane_stats")
    assert not score(case, obs).metrics["success"]


def test_recovered_lookup_and_local_read_retry_keep_the_final_evidence(monkeypatch):
    case = next(c for c in load("synthetic", "live") if c.id == "synthetic-auto-lookup")
    turn = case.turns[0]
    turn.question = "历史上墨子在20260003的分路分布如何？"
    turn.tool = "get_hero_lane_stats"
    turn.allowed = [turn.tool]
    turn.args = {"hero": "墨子", "league": "20260003", "start": None, "end": None}
    turn.reply = "查询结果"
    turn.contains = ["游走 6 次"]
    reads = []

    def lookup(**args):
        reads.append(args["hero_name"])
        if len(reads) == 1:
            raise sqlite3.OperationalError("database is locked")
        if args["hero_name"] != "墨子":
            return []
        return [{"position_name": "游走", "appearances": 6, "known_appearances": 6,
                 "total_appearances": 6, "repeated_lane_appearances": 0}]

    def mutate(body, number):
        if number == 1:
            body["output"][0]["arguments"] = json.dumps(dict(turn.args, hero="墨仔"))

    monkeypatch.setattr("bpmind.tools.hero_lane_stats.query_hero_lanes", lookup)
    obs = _collect(monkeypatch, Budget(3), mutate, case)
    assert reads == ["墨仔", "墨仔", "墨子"]
    result = score(case, obs)
    assert result.metrics["success"], result.failures
    assert result.metrics["calls"] == 3
    obs.runtime.steps = [s for s in obs.runtime.steps if s.reason != "storage"]
    assert score(case, obs).metrics["outside"]


def test_usage_and_redacted_trace(monkeypatch):
    def mutate(body, number):
        if number == 1:
            body["usage"] = {"input_tokens": 11, "output_tokens": 3, "total_tokens": 14}
        else:
            body["output"][0]["content"][0]["text"] = "private-answer"

    obs = _collect(monkeypatch, Budget(2), mutate)
    assert obs.status == "invalid" and [c.tokens for c in obs.calls] == [14, None]
    assert obs.calls[0].usage.input == 11 and obs.calls[0].usage.reasoning is None
    assert "input_tokens" not in evaluate(None, obs)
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


def test_cost_details_sum_matching_calls_without_double_counting(monkeypatch):
    def mutate(body, number):
        body["usage"] = {"input_tokens": 10, "output_tokens": 6, "total_tokens": 16,
                         "input_tokens_details": {"cached_tokens": 0},
                         "output_tokens_details": {"reasoning_tokens": 3, "private": "private-text"}}

    obs = _collect(monkeypatch, Budget(2), mutate)
    numbers = evaluate(None, obs)
    assert numbers["input_tokens"] == 20 and numbers["output_tokens"] == 12
    assert numbers["tokens"] == 32 and numbers["cached_tokens"] == 0 and numbers["reasoning_tokens"] == 6
    assert "private-" not in obs.model_dump_json()


@pytest.mark.parametrize("usage,total", [
    (None, None), ([], None), ({"total_tokens": -1}, None), ({"total_tokens": True}, None),
    ({"total_tokens": 4, "input_tokens": 3, "output_tokens": 2}, 4), ({"total_tokens": 3}, 3),
])
def test_usage_details_require_consistent_nonnegative_numbers(usage, total):
    assert token_usage({"usage": usage}) == (total, None)


@pytest.mark.parametrize("output", [None, [None], [{"type": "message", "content": None}]])
def test_bad_http_200_is_one_failed_call_not_an_aborted_experiment(monkeypatch, output):
    obs = _collect(monkeypatch, Budget(2), lambda body, _: body.update(output=output))
    assert obs.status == "invalid" and len(obs.calls) == 1 and not obs.executions
    assert not obs.answered and not obs.calls[0].attempts
    assert any(step.reason == "invalid_format" for step in obs.runtime.steps)
