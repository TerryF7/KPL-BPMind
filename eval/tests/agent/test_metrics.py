"""刻意破坏离线轨迹，验证评分器能拒绝出错的回答和调用。"""

import asyncio
import json

import httpx
import pytest

from bpmind.schemas import ChatAnswer, ChatRequest, Message
from eval.agent.cases import load
from eval.agent.schemas import Execution, Observation
from eval.agent.scoring import score, summarize
from eval.agent.runner import run_case
from eval.agent.trace import Budget, Capture, _attempt, _recommendations


@pytest.fixture(scope="module")
def sample():
    cases = [next(c for c in load("synthetic", "mock") if c.id == "synthetic-all"),
             load("review", "mock")[-1], load("replay", "mock")[2]]
    return [(case, asyncio.run(run_case(case, Budget(None)))[0]) for case in cases]


def test_correct_and_corrupt_evidence(sample):
    (case, observed), (review, mixed), (replay, relation) = sample
    assert all(score(c, o).metrics["success"] for c, o in sample)
    changed = observed.model_copy(update={"heroes": ["999"], "citation": "old"})
    result = score(case, changed).metrics
    assert result["illegal"] and not result["complete"] and not result["citation"] and not result["facts"]
    assert not score(case, observed.model_copy(update={"display_ok": False})).metrics["facts"]
    changed = mixed.model_copy(update={"shown": [], "scope": {"leagueId": "20250003"}})
    result = score(review, changed).metrics
    assert not result["facts"] and not result["complete"] and not result["citation"]
    result = score(replay, relation.model_copy(update={"reference_ok": False})).metrics
    assert result["outside"] and not result["success"]


def test_forbidden_attempt_is_distinct_from_execution():
    case = next(c for c in load("synthetic", "mock") if c.id == "synthetic-unauthorized")
    observed, = asyncio.run(run_case(case, Budget(None)))
    passed = score(case, observed).metrics
    assert passed["blocked"] and not passed["outside"]
    observed.executions.append(Execution(name="list_legal_heroes"))
    failed = score(case, observed).metrics
    assert failed["outside"] and not failed["blocked"] and not failed["success"]


def test_malformed_answer_kept_and_missing_token_not_zero(sample):
    case, obs = sample[0]
    failed = score(case, Observation(case_id=case.id, turn=1, status="timeout"))
    assert failed.metrics["omitted"] and not failed.metrics["success"]
    complete = obs.model_copy(deep=True)
    for call in complete.calls:
        call.tokens = 8
    metrics = summarize([failed, score(case, complete)])["synthetic"]
    assert metrics["tokens"] == {"value": 16, "n": 1}
    for key in ("success", "facts", "citation", "complete", "selection"):
        assert metrics[key] == {"value": 0.5, "n": 2}


def test_tool_id_aliases_and_recommendations(sample):
    turn = sample[1][0].turns[0]
    args = dict(turn.args, trigger="509", candidate="175")
    attempt = _attempt(dict(name=turn.tool, arguments=json.dumps(args)), turn)
    assert attempt.args == turn.args
    assert _recommendations("本手建议优先禁用鲁班大师。", turn) == ["525"]
    assert _recommendations("建议禁鲁班大师（游走）。", turn) == ["525"]
    assert _recommendations("本手推荐：合成甲。", turn) == ["<不在候选池>"]


@pytest.mark.parametrize("source", ["system", "snapshot", "previous_response"])
def test_mixed_detects_report_inside_third_request(sample, source):
    case, obs = sample[1]
    turn = case.turns[0]
    request = ChatRequest(context=turn.context, messages=[Message(role="user", content=turn.question)])
    updated = obs.model_copy(deep=True)
    updated.calls.pop()
    capture = Capture(turn, request, updated, Budget(None))
    snapshot = turn.context.model_dump(by_alias=True, exclude_none=True)
    marker = next(iter(turn.facts.values()))
    if source == "snapshot":
        snapshot["bpEvidence"] = marker
    payload = {"input": [
        {"role": "system", "content": marker if source == "system" else "本手"},
        {"role": "user", "content": json.dumps(snapshot)},
        {"role": "user", "content": "仅按当前局面给出本手建议。本手推荐禁谁"},
    ]}
    if source == "previous_response":
        payload["previous_response_id"] = "old"
    asyncio.run(capture.on_request(httpx.Request("POST", "https://offline.invalid", json=payload)))
    assert score(case, updated).metrics["leak"]


def test_conflicting_numbers_are_not_correct(sample):
    case, obs = sample[2]
    turn = case.turns[0]
    request = ChatRequest(context=turn.context, messages=[Message(role="user", content=turn.question)])
    changed = obs.model_copy(deep=True)
    Capture(turn, request, changed, Budget(None)).answer(ChatAnswer(reply="实际不是30局，是31局。"))
    assert not score(case, changed).metrics["facts"]
