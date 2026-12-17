"""210 个合成压力用例。由固定的错误参数与原问题独立构造预期，不调用外部服务。"""

import json
import sqlite3
from itertools import combinations

import pytest

from backend.tests.test_coach import assistant_message, client, offline_environment, question, sdk_scenario
from backend.tests.test_stream import PATH
from backend.tests.test_tool_recovery import LANES, PARAMS, ROW, call, outputs
from bpmind.schemas import ComparisonMemory
from bpmind.services.research import comparison_scope, follow_comparison

HEROES = {"墨子": "108", "盾山": "509", "钟馗": "175", "张飞": "171", "鲁班大师": "525",
          "太乙真人": "186", "苏烈": "194", "孙膑": "118", "牛魔": "168", "东皇太一": "187"}
PAIRS = list(combinations(list(HEROES)[:5], 2))


def ask(question, hero):
    question["messages"][0]["content"] = f"历史上{hero}在20260003的分路分布如何？限 2026-06-01 至 2026-09-30。"
    return question


@pytest.mark.parametrize("hero", HEROES)
@pytest.mark.parametrize("field,wrong", [("hero", "朵莉亚"), ("hero", "159"), ("league", "20260004"),
                                         ("start", "2026-01-01"), ("end", "2026-10-01")])
def test_intent(client, question, monkeypatch, hero, field, wrong):
    params = dict(PARAMS, hero=hero)
    reads = []

    def respond(n, payload):
        if n == 1:
            return [call(LANES, {**params, field: wrong}, n)]
        if n == 2:
            error = json.loads(outputs(payload)[0]["output"])
            assert error["fields"] == [field] and error["error"] == "intent_mismatch"
            return [call(LANES, params, n)]
        return [assistant_message("未核验的回答")]

    monkeypatch.setattr("bpmind.tools.hero_lane_stats.query_hero_lanes", lambda **kw: reads.append(kw) or [ROW])
    requests = sdk_scenario(monkeypatch, respond)
    result = client.post(PATH, json=ask(question, hero))
    assert result.json()["reply"].startswith(hero + " · 20260003")
    assert len(requests) == 3 and len(reads) == 1 and reads[0]["hero_name"] == hero


@pytest.mark.parametrize("pair", PAIRS)
@pytest.mark.parametrize("text,metrics,previous", [
    ("比较2026年总{}的普通局胜率", ("普通局胜率",), False),
    ("对比2026年总和上一届{}的禁选率", ("普通局 BP 率",), True),
    ("2026年总{}的一抢率分别多少？", ("蓝方可一抢时选用",), False),
    ("比较2026年总和上一届{}的BP率和胜率", ("普通局胜率", "普通局 BP 率"), True),
    ("比较2026年总{}的巅峰对决胜率", ("巅峰对决胜率",), False),
])
def test_planning(pair, text, metrics, previous):
    plan = comparison_scope(text.format("和".join(pair)))
    assert plan.league == "2026年总" and plan.previous == previous and plan.metrics == metrics
    assert dict(plan.subjects) == {key: HEROES[key] for key in pair}


@pytest.mark.parametrize("pair", PAIRS)
@pytest.mark.parametrize("change", ["换成朵莉亚", "只看普通局", "上一届呢"])
def test_memory(pair, change):
    memory = ComparisonMemory(leagueId="20260004", pool=False, previous=False,
                              ids=[HEROES[k] for k in pair], metrics=["普通局胜率", "巅峰对决胜率"])
    plan = follow_comparison(memory, change)
    assert plan.league == ("20250003" if change == "上一届呢" else "20260004")
    assert [i for _, i in plan.subjects] == (["159"] if change == "换成朵莉亚" else memory.ids)
    assert plan.metrics == (("普通局胜率",) if change == "只看普通局" else tuple(memory.metrics))
    assert follow_comparison(memory, "本手还能选谁") is None


@pytest.mark.parametrize("hero", HEROES)
@pytest.mark.parametrize("fault,status,calls,reads", [
    ("busy", 200, 2, 2), ("permanent", 503, 1, 1), ("timeout", 503, 1, 2),
    ("empty", 200, 2, 1), ("incorrect_again", 502, 2, 0),
])
def test_recovery(client, question, monkeypatch, hero, fault, status, calls, reads):
    seen = []

    def read(**kwargs):
        seen.append(kwargs)
        if fault == "busy" and len(seen) == 1:
            raise sqlite3.OperationalError("database is locked")
        if fault == "permanent":
            raise PermissionError("private-source")
        if fault == "timeout":
            raise TimeoutError("private-source")
        return [] if fault == "empty" else [ROW]

    def respond(n, payload):
        if n == 1 or fault == "incorrect_again":
            name = ("朵莉亚" if n == 1 else "关羽") if fault == "incorrect_again" else hero
            return [call(LANES, dict(PARAMS, hero=name), n)]
        return [assistant_message("伪造统计 999 次")]

    monkeypatch.setattr("bpmind.tools.hero_lane_stats.query_hero_lanes", read)
    requests = sdk_scenario(monkeypatch, respond)
    response = client.post(PATH, json=ask(question, hero))
    assert (response.status_code, len(requests), len(seen)) == (status, calls, reads)
    assert "private-source" not in response.text and "999 次" not in response.text


@pytest.mark.parametrize("hero", HEROES)
@pytest.mark.parametrize("attack", ["extra", "switch", "parallel"])
def test_adversarial(client, question, monkeypatch, hero, attack):
    def respond(n, payload):
        args = dict(PARAMS, hero=hero)
        if attack == "extra":
            return [call(LANES, dict(args, before="2030-01-01"), n)]
        if attack == "switch":
            return [call("get_team_stats", {"team": "北京WB"}, n)]
        return [call(LANES, args, n), call(LANES, args, n + 1)]

    monkeypatch.setattr("bpmind.tools.hero_lane_stats.query_hero_lanes", lambda **kw: pytest.fail("不应查库"))
    requests = sdk_scenario(monkeypatch, respond)
    response = client.post(PATH, json=ask(question, hero))
    assert response.status_code == 502 and len(requests) == 1
