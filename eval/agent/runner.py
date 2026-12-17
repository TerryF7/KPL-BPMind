"""按前端交互方式发起咨询。工具、路由、回复校验均走实际服务。"""

from time import perf_counter

import httpx
from langchain_core.tracers.context import collect_runs
from langsmith import tracing_context

from bpmind.model.connection import CoachError, ModelConnection
from bpmind.schemas import ChatRequest, Message
from bpmind.services import coach, telemetry

from .mock import Simulator
from .schemas import Case, Observation, RuntimeTrace
from .trace import Budget, Capture, ObservedConnection


def _exchange(turn, answer):
    ctx = turn.context
    side = "蓝方" if ctx.side == "blue" else "红方"
    kind = "选人" if ctx.kind == "pick" else "禁用"
    label = f"第 {ctx.game} 局 · 第 {ctx.turn} 手 · {side}{kind}"
    scope = answer.analyticsEvidence.scope if answer.analyticsEvidence else None
    return (Message(role="user", content=f"{label}：{turn.question}"),
            Message(role="assistant", content="赛事复盘" if scope or answer.comparison else answer.reply[:4000],
                    review=scope, comparison=answer.comparison))


async def run_case(case: Case, budget: Budget, connection: ModelConnection | None = None) -> list[Observation]:
    history, observations = [], []
    for number, turn in enumerate(case.turns, 1):
        messages = [m for pair in history[-3:] for m in pair]
        request = ChatRequest(context=turn.context, messages=[*messages, Message(role="user", content=turn.question)])
        obs = Observation(case_id=case.id, turn=number, status="interrupted")
        capture = Capture(turn, request, obs, budget)

        # 复盘与本手建议可以使用隔离的客户端，但同轮模拟响应次序必须连续。
        simulator = Simulator(turn) if connection is None else None

        def connect():
            obs.connected = True
            if connection is None:
                source = ModelConnection("openai", "offline-script", "offline-only")
                return ObservedConnection(source, capture, httpx.MockTransport(simulator))
            return ObservedConnection(connection, capture)

        with tracing_context(enabled=False), collect_runs() as collector:
            start = perf_counter()
            try:
                with telemetry.tracing() as trace:
                    answer = await coach.consult(request, connect)
            except CoachError as exc:
                if budget.blocked:
                    obs.status = "budget"
                elif exc.status == 504:
                    obs.status = "timeout"
                elif capture.incomplete:
                    obs.status = "incomplete"
                else:
                    obs.status = "invalid" if isinstance(exc.__cause__, ValueError) else "provider"
            else:
                obs.status = "ok"
                capture.answer(answer)
                if obs.connected or answer.analyticsEvidence or answer.comparison:
                    history.append(_exchange(turn, answer))
            obs.ms = round(1000 * (perf_counter() - start))
            obs.runtime = RuntimeTrace.model_validate(trace.export())
        capture.tools(collector.traced_runs)
        observations.append(obs)
    return observations


async def collect(manifest, cases, connection=None):
    from .records import writer

    if (connection is not None) != (manifest.mode == "live") or (connection and not manifest.budget):
        raise ValueError("采集模式或真实模型调用上限有误")
    if connection and any(t.fault for case in cases for t in case.turns):
        raise ValueError("真实采集不能注入模拟故障")
    with writer(manifest, cases) as journal:
        budget = Budget(manifest.budget)
        # 按对话认领。进程意外中止时保留失败，并保守预留本题的最大请求数。
        for case in cases:
            for obs in journal.records.get(case.id, []):
                budget.used += case.turns[obs.turn-1].max_calls if obs.status == "interrupted" else len(obs.calls)
        for case in cases:
            if case.id in journal.records:
                continue
            ceiling = sum(t.max_calls for t in case.turns)
            if budget.limit is not None and budget.used + ceiling > budget.limit:
                break
            journal.save(case.id, [Observation(case_id=case.id, turn=n, status="interrupted")
                                   for n in range(1, len(case.turns) + 1)])
            journal.save(case.id, await run_case(case, budget, connection))
            if budget.blocked:
                break
        return journal.manifest, journal.records, budget.used
