"""隔离进程运行。只允许合成 HTTP 传输，原样保留服务端工具和业务校验。"""

import asyncio
import hashlib
import json
from contextlib import nullcontext
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import httpx
from langchain_core.tracers.context import collect_runs
from langsmith import tracing_context
from openai import AsyncOpenAI

import bpmind
from bpmind.model.connection import CoachError, ModelConnection
from bpmind.schemas import ChatRequest, Message
from bpmind.services import coach, telemetry
from eval.agent.mock import _call, _message, _result
from eval.agent.records import ROOT, digest
from eval.agent import runner
from .tasks import HEROES, LANES, PREVIOUS, gold, position, tasks

POOL = "list_legal_heroes"
HERO = "get_hero_stats"
PLAYER = "get_player_stats"


class Script:
    """根据当前授权和消息选择只读工具；不读取题库预期或实际统计。"""

    def __init__(self):
        self.requests = 0
        self.attempts = []

    def __call__(self, request):
        payload = json.loads(request.content)
        available = [item["name"] for item in payload.get("tools", [])]
        output = self.choose(payload["input"], available)
        self.requests += 1
        if output["type"] == "function_call":
            self.attempts.append(output["name"])
        return httpx.Response(200, json=dict(id=f"resp_sim_{self.requests}", object="response", created_at=0,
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


async def ask(step, history, fault):
    script, errors = Script(), []
    request = ChatRequest(context=position(), messages=[*history, Message(role="user", content=step.question)])
    answer = failure = None
    with tracing_context(enabled=False), collect_runs() as collector, fault_context(fault, errors), telemetry.tracing() as live:
        start = perf_counter()
        try:
            async with asyncio.timeout(45):
                answer = await coach.consult(request, lambda: Offline(script))
        except (CoachError, TimeoutError) as exc:
            failure = type(exc).__name__
        elapsed = round((perf_counter() - start)*1000, 2)
    tools = list(_executed(collector.traced_runs))
    trace = live.export()
    review = answer.analyticsEvidence if answer else None
    pool = answer.evidence if answer else None
    reply = answer.reply if answer else ""
    if answer:
        history.extend(runner.exchange(request.context, step.question, answer))
    facts = []
    if review:
        for fact in review.facts:
            if f"{fact.label}  {fact.value}" in reply.splitlines():
                facts.append([fact.label, fact.value, fact.numerator, fact.denominator])

    def linked(evidence):
        if not evidence or not evidence.callId:
            return False
        identifier = hashlib.sha256(evidence.callId.encode()).hexdigest()[:16]
        return any(s.get("callId") == identifier for s in trace["steps"])

    return dict(trace=trace, ms=elapsed, requests=script.requests, attempts=script.attempts,
                injected=len(errors), failure=failure, executed=tools, facts=facts,
                scope=review.scope.model_dump(exclude_none=True) if review and review.scope else {},
                reviewId=linked(review), poolId=linked(pool),
                lane=pool.lane if pool else None,
                heroes=[h.id for h in pool.heroes if h.name in reply] if pool else [],
                clarify=bool("请" in reply and not pool and not review),
                local="蓝方尚未选人" in reply and "红方尚未选人" in reply,
                partial="部分完成" in reply, tokens=None if script.requests else 0)


async def collect():
    folder = ROOT / "backend/bpmind"
    if Path(bpmind.__file__).resolve().parent != folder:
        raise ValueError("请使用当前项目的后端")
    expected = gold()
    plan = tasks()
    cases = []
    # 预热不计入报告，避免初始化时间只落在首个混合问题上。
    await ask(plan[-2].steps[0], [], "")
    for task in plan:
        history = []
        cases.append([await ask(step, history, task.fault) for step in task.steps])
    sources = [Path(__file__), Path(__file__).with_name("tasks.py"), Path(runner.__file__)]
    return {
        "protocol": digest([p.read_text() for p in sources]),
        "prompts": digest([(folder / file).read_text() for file in ("model/prompts.py", "agent/review.py")]),
        "plan": fingerprint(plan, expected), "model": "fixed-mock", "timeout": 45,
        "code": digest({str(p.relative_to(folder)): p.read_text() for p in folder.rglob("*.py")}),
        "rows": cases,
    }


def fingerprint(plan, expected):
    from dataclasses import asdict
    from kpl_core import dataset
    return digest([dataset.SHA256, [asdict(t) for t in plan], position().model_dump(), expected])
