"""固定总输出上限。启动一题前先占满两组额度，中断和失败不重新采样。"""

import asyncio
import json
from time import perf_counter

from bpmind.agent.pair_review import run_review
from bpmind.model.connection import model_session, prepare_model
from bpmind.services import telemetry

from .. import records
from ..pair_review import Script
from ..trace import Budget, ObservedConnection, _object, token_usage
from .batch import COST, LIMITS, Arm, Batch, Call, Question, Result
from .stages import CONTINUATIONS


class Requests:
    """在 HTTP 发送边界核对预算与会商角色，不保留请求体或供应商原文。"""

    def __init__(self, limit, schemas, *, effort=None):
        self.limit = limit
        self.effort = effort
        self.remaining = set(schemas)
        self.budget = Budget(len(self.remaining))
        self.failed = False
        self.usage = {}

    async def on_request(self, request):
        self.budget.reserve()
        body = json.loads(await request.aread())
        name = body["text"]["format"]["name"]
        if (name not in self.remaining or body.get("tools") or body.get("previous_response_id")
                or body.get("store") is not False or body.get("max_output_tokens") != self.limit
                or (body.get("reasoning") or {}).get("effort") != self.effort
                or [msg["role"] for msg in body["input"]] != ["system", "user"]):
            raise ValueError("会商请求与角色、上下文或输出预算不符")
        self.remaining.remove(name)
        request.extensions["pair_role"] = name.removeprefix("Pair").lower()

    async def on_response(self, response):
        if not response.is_success:
            self.failed = True
            return
        role = response.request.extensions["pair_role"]
        self.usage[role] = token_usage(_object(await response.aread()))


async def assess(q: Question, arm: Arm, names, connection, *, effort=None, common_prompt=False):
    single = arm == "single"
    limit = LIMITS[arm]
    capture = Requests(limit, ["PairCombined"] if single else ["PairLineup", "PairOpponent"], effort=effort)
    start = perf_counter()
    with telemetry.tracing() as trace:
        telemetry.route("draft_review", max_requests=COST[arm])
        try:
            async with asyncio.timeout(telemetry.LIMITS["ms"] / 1000) as deadline:
                trace.deadline = deadline
                if connection is None:
                    answer = await run_review(q.prepared, Script(limit), names=names,
                                              single=single, output_limit=limit)
                else:
                    watched = ObservedConnection(connection, capture)
                    async with model_session(watched, max_tokens=limit) as model:
                        answer = await run_review(q.prepared, model, names=names, single=single,
                                                  output_limit=limit, effort=effort, common_prompt=common_prompt)
        except TimeoutError:
            reviews = []
            failures = {"lineup": "deadline", "opponent": "deadline"}
        else:
            result = answer.pairReview
            if result.options != q.prepared.options or result.source != q.prepared.source:
                raise ValueError("模型评审改写了已冻结的证据")
            reviews = result.reviews
            failures = {s["step"]: s["reason"] for s in trace.steps
                        if s["step"] in ("lineup", "opponent") and s["reason"]}
    if connection and (trace.requests != capture.budget.used or capture.budget.blocked
                       or len(capture.remaining) + trace.requests != COST[arm]):
        raise ValueError("会商请求与传输计数不符，停止采集")
    calls = {}
    if connection:
        for step in trace.steps:
            if step["kind"] == "model" and step["status"] != "running":
                role = step["step"].removeprefix("model_")
                total, usage = capture.usage.get(role, (None, None))
                calls[role] = Call(ms=step["ms"], tokens=total, usage=usage)
    totals = [c.tokens for c in calls.values()]
    row = Result(ms=telemetry.elapsed(start), requests=trace.requests, reviews=reviews, failures=failures,
                 calls=calls, tokens=sum(totals) if totals and None not in totals else None)
    row.check(q, arm)
    return row, capture.failed or "model_error" in failures.values()


async def collect(batch: Batch, names, connection=None, *, progress=None):
    if (batch.mode == "live") != (connection is not None):
        raise ValueError("真实与模拟模式不能混用")
    if connection:
        await prepare_model()
    with records.lock(batch.run, write=True):
        batch.resume()
        cost = sum(COST[arm] for arm in batch.limits)
        queue = iter(q for q in batch.questions if str(q.number) not in batch.results)
        all_turns = any(q.turn + 1 not in CONTINUATIONS for q in batch.questions)
        stopped = False

        async def worker():
            nonlocal stopped
            while not stopped:
                if batch.budget is not None and batch.used + cost > batch.budget:
                    return
                q = next(queue, None)
                if q is None:
                    return
                # 认领到持久化之间没有 await。不同协程和进程均不能重复认领。
                group = {arm: Result.interrupted(arm) for arm in batch.limits}
                batch.results[str(q.number)] = group
                batch.save()
                arms = list(group)
                # 同一手每隔 20 题重复，交替先跑的评审组，避免某一手永远先测同一路径。
                if (q.number + ((q.number - 1) // 20 if all_turns else 0)) % 2 == 0:
                    arms.reverse()
                for arm in arms:
                    if stopped:
                        return
                    row, failed = await assess(q, arm, names, connection, effort=batch.effort,
                                               common_prompt=batch.common_prompt)
                    group[arm] = row
                    batch.save()
                    if progress:
                        progress(q.number, arm, row)
                    if failed:
                        stopped = True
                        return

        async with asyncio.TaskGroup() as tasks:
            for _ in range(3):
                tasks.create_task(worker())
    return batch
