"""合成工具输出，验证统计回答和追踪引用严格来自本轮。"""

import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from bpmind.agent.bindings import BPTurn, TOOLS
from bpmind.agent.graph import _answer
from bpmind.schemas import Context
from bpmind.services.routing import TurnPolicy
from bpmind.services.telemetry import tracing


def _run(kind, data, question="查询统计", reply="命中率 99%，必然克制。", call_id="raw_id"):
    ref = dict(decisionDate="2026-10-10", start="2026-10-06", leagueId="20260004", matchIds=["12"])
    position = Context(game=1, turn=1, side="blue", team="A", kind="ban", phase="合成", history=[],
                       legalHeroes=[], bestOf=3, globalBP=True, gameVersion="合成",
                       bpReference=ref if kind == "relations" else None)
    turn = BPTurn(position, TurnPolicy("none", (), kind))
    name = TOOLS[kind].tool.name
    args = dict(hero="合成甲", turn=None) if kind == "relations" else dict(hero="合成甲", league=None, start=None, end=None)
    messages = [
        HumanMessage(question),
        AIMessage("", tool_calls=[{"name": name, "id": "raw_id", "args": args}]),
        ToolMessage(json.dumps(data), name=name, tool_call_id=call_id),
        AIMessage(reply),
    ]
    with tracing() as trace:
        answer = _answer(turn, {"messages": messages})
    step, = trace.steps
    assert step["kind"] == "answer" and step["step"] == "statistics"
    assert step["callId"] and "raw_id" not in str(step)
    assert "99%" not in answer.reply and "必然克制" not in answer.reply
    return answer.reply, step


def test_lane_counts_use_known_denominator_and_separate_missing():
    rows = [
        dict(position_name="游走", appearances=3, known_appearances=4, repeated_lane_appearances=1),
        dict(position_name="中路", appearances=1, known_appearances=4, repeated_lane_appearances=0),
        dict(position_name=None, appearances=2, known_appearances=4, repeated_lane_appearances=0),
    ]
    data = dict(hero="合成甲", league=None, start=None, end=None, rows=rows)
    reply, step = _run("lanes", data)
    assert "游走 3 次" in reply and "3/4（75.0%）" in reply and "中路 1 次" in reply
    assert "1 次同队有重复" in reply and "分路缺失 2 次" in reply
    assert step["refs"] == [0, 1, 2]
    empty, step = _run("lanes", dict(data, rows=[]))
    assert empty == "该范围没有匹配记录。" and not step["refs"]
    with pytest.raises(ValueError):
        _run("lanes", dict(data, hero="合成乙"))


@pytest.fixture
def report():
    return dict(hero="合成甲", turn=None, start="2026-10-06", before="2026-10-10", limitedSeries=True,
                league="合成赛事", leagueId="20260004", games=30, heroes={"1": "合成甲", "2": "合成乙"},
                rows=[dict(kind="partner", anchorIds=["1"], heroIds=["2"], turns=[],
                           hits=4, opportunities=7, baseHits=9, baseOpportunities=60)])


def test_reference_window_and_sample_count(report):
    reply, step = _run("relations", report)
    assert "合成甲" in reply and "合成乙" in reply and "4/7" in reply and "9/60" in reply
    assert "指定系列赛" in reply and step["refs"] == [0, 1]
    short, step = _run("relations", report, "只回答查询的参考样本共几局，用数字加“局”。")
    assert short == "30局。" and step["refs"] == [0]
    empty, step = _run("relations", dict(report, rows=[]))
    assert "没有达到展示条件" in empty and step["refs"] == [0]


@pytest.mark.parametrize("change", [{"leagueId": "20260003"}, {"before": "2026-10-11"}, {"limitedSeries": False},
                                    {"hero": "合成乙"}, {"turn": 20}])
def test_wrong_scope_rejected(report, change):
    with pytest.raises(ValueError, match="范围不符"):
        _run("relations", report | change)


def test_unrelated_call_or_lookup_error():
    with pytest.raises(ValueError, match="引用与查询不符"):
        _run("relations", {}, call_id="other")
    reply, step = _run("relations", {"error": "private error"})
    assert "暂不可用" in reply and "private" not in reply
    assert step["status"] == "partial" and step["refs"] == []
