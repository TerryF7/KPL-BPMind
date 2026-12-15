"""简写回填必须能从同一请求的局面还原；脚本不改正式工具。"""

import asyncio
import json

import pytest

from bpmind.tools.legal_heroes import Lookup, lookup
from eval.agent.cases.synthetic import cases
from eval.agent.payload_check import check, compact_result


def test_mock_requests_and_local_answer():
    turn = next(c.turns[0] for c in cases() if c.id == "synthetic-all")
    result = asyncio.run(check(turn))
    assert result["full"] > result["short"]
    assert result["full_request"] > result["short_request"]


@pytest.mark.parametrize("change", ["id", "order", "unknown", "name"])
def test_reject_unverifiable_projection(change):
    turn = next(c.turns[0] for c in cases() if c.id == "synthetic-all")
    evidence = lookup(turn.context, Lookup(lane=None), "call").model_dump()
    if change == "id":
        evidence["callId"] = "old"
    elif change == "order":
        evidence["heroes"].reverse()
    elif change == "unknown":
        evidence["unknownLaneCount"] += 1
    else:
        evidence["heroes"][0]["name"] = "另一名英雄"
    payload = {"input": [
        {"role": "user", "content": turn.context.model_dump_json(by_alias=True)},
        {"type": "function_call_output", "output": json.dumps(evidence), "call_id": "call"},
    ]}
    with pytest.raises(ValueError):
        compact_result(payload)
