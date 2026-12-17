"""隔离进程运行。只允许合成 HTTP 传输，原样保留服务端工具和业务校验。"""

import asyncio
import hashlib
import json
import re
from contextlib import nullcontext
from functools import partial
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

import httpx
from langchain_core.tracers.context import collect_runs
from langsmith import tracing_context
from openai import AsyncOpenAI

import bpmind
from bpmind.model.connection import CoachError, ModelConnection
from bpmind.schemas import ChatRequest, Message
from bpmind.services import coach
from bpmind.services.routing import TurnPolicy, review_league
from eval.agent.mock import _call, _message, _result
from eval.agent.records import ROOT, digest
from .tasks import CURRENT, HEROES, LANES, PREVIOUS, gold, position, tasks

OLD = ROOT / "data/verification/agent-source/phase1"
POOL = "list_legal_heroes"
HERO = "get_hero_stats"
PLAYER = "get_player_stats"


class Script:
    """根据当前授权和消息选择只读工具；不读取题库预期或实际统计。"""

    def __init__(self):
        self.events = []
        self.attempts = []

    def __call__(self, request):
        payload = json.loads(request.content)
        available = [item["name"] for item in payload.get("tools", [])]
        if payload.get("instructions") == "只输出 review 或 draft":
            output = _message("review" if re.search(r"一抢|赛季|夏季赛|上一届", payload["input"]) else "draft")
        else:
            output = self.choose(payload["input"], available)
        items = payload["input"] if isinstance(payload["input"], list) else []
        users = [m["content"] for m in items if m.get("role") == "user"]
        snapshot = bool(users and isinstance(users[0], str) and '"legalHeroes"' in users[0]
                        and users[0].lstrip().startswith("{"))
        self.events.append(dict(step="model", status="ok", tools=available, snapshot=snapshot,
                                classifier=not isinstance(payload["input"], list),
                                has_result=any(i.get("type") == "function_call_output" for i in items),
                                selected=output.get("name")))
        if output["type"] == "function_call":
            self.attempts.append(output["name"])
        return httpx.Response(200, json=dict(id=f"resp_sim_{len(self.events)}", object="response", created_at=0,
            status="completed", model=payload["model"], output=[output], parallel_tool_calls=False,
            tool_choice=payload.get("tool_choice", "auto"), tools=payload.get("tools", []),
            text=payload.get("text", {"format": {"type": "text"}})))

    def choose(self, items, tools):
        for result in items:
            if result.get("type") == "function_call_output":
                data = _result(result)
                link = {"callId": result["call_id"]}
                if "heroes" in data:
                    return _message(dict(link, exampleHeroId=next((h["id"] for h in data["heroes"]), None)))
                indices = [i for i, f in enumerate(data.get("facts", [])) if "一抢" in f["label"]]
                return _message(dict(link, indices=indices[:8]))
        text = next((m["content"] for m in reversed(items) if m.get("role") == "user"), "")
        if HERO in tools:
            if "梓墨" in text and PLAYER in tools:
                return _call(PLAYER, dict(team="北京WB", player="梓墨", hero=None), 1)
            return _call(HERO, dict(hero=next((h for h in HEROES if h in text), None), turn=None), 1)
        if POOL in tools:
            return _call(POOL, dict(lane=next((l for l in LANES if l in text), None)), 1)
        return _message("无法核验。")


class Offline(ModelConnection):
    def __init__(self, script):
        super().__init__("openai", "fixed-mock", "mock", "https://offline.invalid")
        self.script = script

    def client(self):
        client = httpx.AsyncClient(transport=httpx.MockTransport(self.script))
        return AsyncOpenAI(api_key=self.api_key, base_url=self.endpoint, http_client=client, max_retries=0)


def broad(domain, position, text, previous):
    # A 组隔离基线。只按数据域区分整届与本手，不对各域中的工具再做意图筛减。
    if position.bp_reference:
        raise ValueError("基础组不能接收受限回放")
    if domain == "review":
        anchor = previous.leagueId if previous else None
        relative = "previous" if "上一届" in text else None
        return TurnPolicy("none", (), "analytics", review_league(text, anchor), relative, anchor)
    return TurnPolicy("auto", (), "lanes")


def fault_context(fault, errors):
    if not fault:
        return nullcontext()
    from bpmind.agent import comparison

    def read(snapshot, league, hero):
        if (league, hero) == (PREVIOUS, "128") and (not errors or fault == "partial"):
            errors.append("timeout")
            raise TimeoutError
        return original(snapshot, league, hero)

    original = comparison.read_rate
    return patch.object(comparison, "read_rate", read)


def _executed(runs):
    for r in runs:
        if r.run_type == "tool":
            yield r.name
        yield from _executed(r.child_runs or [])


def legacy_trace(events, tools):
    """单步组一次最多执行一个工具，选择工具的模型请求必须先于工具执行。"""
    steps = []
    if events and events[0]["classifier"]:
        steps.append(events[0])
        events = events[1:]
    steps.append(dict(step="route", status="ok"))
    pending = list(tools)
    for event in events:
        steps.append(event)
        if pending and event["selected"] == pending[0]:
            steps.append(dict(step=pending.pop(0), status="ok"))
    if pending:
        raise ValueError("工具执行与模型请求无法对应")
    if any(name in {HERO, PLAYER} for name in tools):
        # 回填只确认复盘选行。其后独立携带局面、无工具的请求才代表识别了第二项意图。
        mixed = any(a["has_result"] and b["snapshot"] and not b["has_result"] and not b["tools"]
                    for a, b in zip(events, events[1:]))
        domain = "mixed" if mixed else "review"
    else:
        domain = "agent" if tools else "local" if not events else "direct"
    return dict(traceId=uuid4().hex, route=domain, steps=steps)


async def ask(arm, step, history, fault):
    from bpmind import agent
    script, errors = Script(), []
    request = ChatRequest(context=position(), messages=[*history, Message(role="user", content=step.question)])
    answer = None
    scope = nullcontext()
    if arm == "C":
        from bpmind.services.telemetry import tracing
        scope = tracing()
    failure = None
    with tracing_context(enabled=False), collect_runs() as collector, fault_context(fault if arm == "C" else "", errors):
        start = perf_counter()
        try:
            with scope as live:
                async with asyncio.timeout(45):
                    router = nullcontext()
                    if arm == "A" and not coach.local_query(step.question):
                        async with Offline(script).client() as client:
                            domain = await client.responses.create(
                                model="fixed-mock", input=step.question,
                                instructions="只输出 review 或 draft", store=False)
                        router = patch.object(agent, "plan_turn", partial(broad, domain.output_text))
                    with router:
                        answer = await coach.consult(request, lambda: Offline(script))
        except (CoachError, TimeoutError) as exc:
            failure = type(exc).__name__
        elapsed = round((perf_counter() - start)*1000, 2)
    tools = list(_executed(collector.traced_runs))
    if arm == "C":
        trace = live.export()
    else:
        trace = legacy_trace(script.events, tools)
    review = answer.analyticsEvidence if answer else None
    pool = answer.evidence if answer else None
    reply = answer.reply if answer else ""
    if review and review.scope:
        history.extend([Message(role="user", content=step.question),
                        Message(role="assistant", content="赛事复盘", review=review.scope)])
    elif reply:
        history.extend([Message(role="user", content=step.question), Message(role="assistant", content=reply[:4000])])
    facts = []
    if review:
        for fact in review.facts:
            if f"{fact.label}  {fact.value}" in reply.splitlines():
                facts.append([fact.label, fact.value, fact.numerator, fact.denominator])
    def linked(evidence):
        if not evidence or not evidence.callId:
            return False
        identifier = hashlib.sha256(evidence.callId.encode()).hexdigest()[:16]
        if tools and evidence.callId == "call_mock_1":
            return True
        return any(s.get("callId") == identifier for s in trace["steps"])

    return dict(trace=trace, ms=elapsed, requests=len(script.events), attempts=script.attempts,
                injected=len(errors), failure=failure, executed=tools, facts=facts,
                scope=review.scope.model_dump(exclude_none=True) if review and review.scope else {},
                reviewId=linked(review), poolId=linked(pool),
                lane=pool.lane if pool else None,
                heroes=[h.id for h in pool.heroes if h.name in reply] if pool else [],
                clarify=bool("请" in reply and not pool and not review),
                local="蓝方尚未选人" in reply and "红方尚未选人" in reply,
                partial="部分完成" in reply, tokens=None if script.events else 0)


async def collect(arm):
    folder = (ROOT / "backend" if arm == "C" else OLD) / "bpmind"
    if Path(bpmind.__file__).resolve().parent != folder:
        raise ValueError("被测目录不符，请按 README 设置 PYTHONPATH")
    expected = gold()
    plan = tasks()
    cases = []
    # 预热不计入报告，避免初始化时间只落在首个混合问题上。
    await ask(arm, plan[-2].steps[0], [], "")
    for task in plan:
        history = []
        cases.append([await ask(arm, step, history, task.fault) for step in task.steps])
    return {"arm": arm, "localPools": arm == "C", "protocol": digest([Path(__file__).read_text(), Path(__file__).with_name("tasks.py").read_text()]),
            "prompts": digest([(folder / file).read_text() for file in ("model/prompts.py", "agent/review.py")]), "plan": fingerprint(plan, expected), "model": "fixed-mock", "timeout": 45,
            "code": digest({str(p.relative_to(folder)): p.read_text() for p in folder.rglob("*.py")}),
            "rows": cases}


def fingerprint(plan, expected):
    from dataclasses import asdict
    from kpl_core import dataset
    # 冻结版本没有这三个可选字段。只有未设置时才与旧题面等价，有值仍须参与摘要。
    context = position().model_dump()
    for key in ("blue_team_id", "red_team_id", "shared_pick_ids"):
        if context.get(key) is None:
            context.pop(key, None)
    return digest([dataset.SHA256, [asdict(t) for t in plan], context, expected])
