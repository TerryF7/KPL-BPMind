"""网页与命令行共用的问答入口，先处理本地核对，再按需连接模型。"""

import asyncio
import re
import sqlite3
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import replace
from time import perf_counter

from ..draft.checks import LaneCheck, local_report
from ..draft.decision import decision
from ..draft.lanes import double_pick
from ..draft.pair_review import prepare_review, review_route
from ..history.lanes import with_match_lanes
from ..history.patches import retrieve
from ..history.tournament import LookupProblem
from ..model.connection import (
    PROVIDER_URLS, CoachError, ModelConnection, model_session, normalize_base_url, prepare_model, probe_connection,
)
from ..schemas import Action, BPReference, ChatAnswer, ChatRequest, Context, DraftReviewRequest, Hero, HeroId, ReviewInputs, WireModel
from . import telemetry
from .conversation import bounded_request
from .planning import Task, append_draft, candidate_answer, execute, plan_tasks
from .research import compare, comparison_scope, follow_comparison
from .review_policy import apply_profile
from .routing import TOOL_REQUEST, detailed_advice, draft_question, local_query, plan_turn, round_advice
from .team_pool import team_pool

# 保留原有局面和模型连接导出，兼容已有脚本。
__all__ = [
    "Action", "BPReference", "ChatAnswer", "ChatRequest", "Context", "Hero", "HeroId", "WireModel",
    "CoachError", "ModelConnection", "PROVIDER_URLS", "answer", "consult", "normalize_base_url", "probe_connection",
]


async def consult(request: ChatRequest | LaneCheck | ReviewInputs, connect: Callable[[], ModelConnection]) -> ChatAnswer:
    """网页和 CLI 共享路由，按需为问答或评审读取连接。"""
    with nullcontext() if telemetry.current() else telemetry.tracing():
        try:
            async with asyncio.timeout(telemetry.LIMITS["ms"] / 1000) as deadline:
                telemetry.current().deadline = deadline
                try:
                    result = await _consult(request, connect)
                finally:
                    telemetry.current().deadline = None
        except TimeoutError as exc:
            telemetry.record("answer", "timeout", kind="answer", reason="deadline")
            raise CoachError(504, "咨询超时，请缩小查询范围。") from exc
        status = telemetry.current().status
        telemetry.record("answer", "ok" if status == "running" else status, kind="answer")
        return result


async def _consult(request, connect):
    position = await with_match_lanes(request.context)
    request = request.model_copy(update={"context": position})
    if isinstance(request, ReviewInputs):
        return await _pair_review(request, connect)
    if isinstance(request, ChatRequest):
        start = perf_counter()
        request = bounded_request(request)
        telemetry.record("context", "ok", kind="context", ms=telemetry.elapsed(start))
        question = request.messages[-1].content

        async def ask(subtask, **kw):
            return await answer(subtask, connect(), **kw)

        if evidence := retrieve(position, question):
            return await _knowledge(question, evidence, connect)
        if question.strip("。！？ ") == "重试本手建议":
            telemetry.route("direct")
            return await ask(request, draft_only=True)
        if not position.bp_reference or position.bp_reference.live:
            if response := await _research(request, question, connect, ask):
                return response
        if round_advice(question) and not double_pick(position):
            telemetry.route("local")
            plan = await asyncio.to_thread(decision, position)
            telemetry.record("decision", "ok", kind="plan")
            return ChatAnswer(reply=plan.render())
        if reply := await asyncio.to_thread(team_pool, position, question):
            telemetry.route("local")
            telemetry.record("player_pool", "ok")
            return ChatAnswer(reply=reply)
        query = local_query(question)
        if query is None:
            if tasks := plan_tasks(request):
                return await execute(request, tasks, ask)
            previous = request.messages[-2].review if len(request.messages) > 1 else None
            policy = plan_turn(request.context, request.messages[-1].content, previous)
            if policy.candidates == "required" and not question.startswith(TOOL_REQUEST):
                telemetry.route("local")
                lane = policy.requested_lanes[0] if policy.requested_lanes else None
                return candidate_answer(request, Task("candidates", lane=lane))
            if policy.history == "analytics":
                if draft := draft_question(question):
                    tasks = (Task("review", hint=question), Task("draft", hint=draft))
                    return await execute(request, tasks, ask)
                telemetry.route("review")
            else:
                telemetry.route("agent" if policy.queries else "direct")
            return await ask(request)
        request = LaneCheck(context=request.context, check=query)
    telemetry.route("local")
    start = perf_counter()
    reply = await asyncio.to_thread(local_report, request)
    telemetry.record("local_check", "ok", ms=telemetry.elapsed(start))
    return ChatAnswer(reply=reply)


async def _knowledge(question, evidence, connect):
    telemetry.route("knowledge", max_requests=1)
    matched = evidence.startswith("【正式服公告")
    telemetry.record("knowledge", "ok" if matched else "clarify", reason=None if matched else "missing_data")
    if not matched or not re.search(r"怎么用|如何使用|怎么应对|如何应对|战术建议", question):
        return ChatAnswer(reply=evidence)
    await prepare_model()
    from openai import APIError
    from ..agent.knowledge import application

    try:
        async with model_session(connect(), max_tokens=512) as model:
            suggestion = await application(model, question, evidence)
    except (ValueError, CoachError, APIError):
        telemetry.record("knowledge", "partial", kind="answer", reason="unavailable")
        return ChatAnswer(reply=evidence + "\n战术建议暂不可用。")
    return ChatAnswer(reply=evidence + "\n\n【战术推断】" + suggestion)


async def _research(request, question, connect, ask):
    previous = request.messages[-2].comparison if len(request.messages) >= 3 else None
    if not previous and not re.search(r"对比|比较|分别|相比|谁更|上一?届|近两届|英雄池", question):
        return None
    try:
        plan = await asyncio.to_thread(follow_comparison, previous, question) if previous else None
        if plan:
            telemetry.record("memory", "ok", kind="context")
        else:
            plan = await asyncio.to_thread(comparison_scope, question)
        if not plan:
            return None
        telemetry.route("comparison")
        if not plan.pool and not plan.metrics:
            metrics = await _select_metrics(question, connect)
            plan = replace(plan, metrics=metrics)
        result = await compare(plan)
    except LookupProblem as exc:
        telemetry.record("scope", "clarify", kind="plan", reason="scope")
        return ChatAnswer(reply=str(exc))
    except (OSError, sqlite3.Error) as exc:
        raise CoachError(503, "暂时无法读取赛事数据。") from exc
    if draft := draft_question(question):
        await append_draft(result, request, draft, ask)
    return result


async def _select_metrics(question, connect):
    await prepare_model()
    from openai import APIError
    from ..agent.metric_plan import plan_metrics

    try:
        async with model_session(connect(), max_tokens=512) as model:
            return await plan_metrics(model, question)
    except (ValueError, CoachError, APIError):
        telemetry.record("metric_plan", "partial", kind="plan", reason="local_only")
        return ("普通局胜率", "普通局 BP 率")


async def _pair_review(request: ReviewInputs, connect: Callable[[], ModelConnection]) -> ChatAnswer:
    draft = isinstance(request, DraftReviewRequest)
    start = perf_counter()
    prepared = await asyncio.to_thread(prepare_review, request)
    route = review_route(request.context.turn, request.strategy if draft else "dual", prepared)
    route_name = "draft_review" if draft else "pair_review"
    telemetry.record("pair_evidence", "ok", kind="context", ms=telemetry.elapsed(start))

    def routed(answer):
        return answer.model_copy(update={"reviewRoute": route}) if draft else answer

    if not prepared.options:
        telemetry.route(route_name, max_requests=1 if route.execution == "single" else 2)
        return routed(ChatAnswer(reply=prepared.source, pairReview=prepared))
    try:
        connection = connect()
    except CoachError as exc:
        if exc.status not in (409, 503):
            raise
        telemetry.route(route_name, max_requests=1 if route.execution == "single" else 2)
        telemetry.record("pair_merge", "ok", kind="answer", reason="local_only")
        hint = "请刷新页面以确认当前连接。" if exc.status == 409 else "请在「AI 辅助」连接模型后再发起评审。"
        route = route.model_copy(update={"execution": "local", "reason": hint})
        label = "本地候选" if draft else "本地双选方案"
        return routed(ChatAnswer(reply=f"仅展示{label}。" + hint, pairReview=prepared))

    route = apply_profile(route, connection)
    single = route.execution == "single"
    telemetry.route(route_name, max_requests=1 if single else 2)
    await prepare_model()
    from ..agent.pair_review import run_review

    limit = 4000 if single else 2000
    async with model_session(connection, max_tokens=limit) as model:
        return routed(await run_review(prepared, model, names={h.id: h.name for h in request.roster},
                                       single=single, output_limit=limit, effort=connection.review_effort))


async def answer(request: ChatRequest, connection: ModelConnection, *, draft_only=False) -> ChatAnswer:
    await prepare_model()
    from langchain_core.exceptions import ModelRefusalError
    from openai import APIError, APITimeoutError

    from ..agent import run_bp_agent

    try:
        # 本轮推荐的推理和可见正文共享输出额度，仍只发一次请求。
        question = request.messages[-1].content
        limit = 2000 if double_pick(request.context) or round_advice(question) or detailed_advice(question) else 1000
        async with model_session(connection, max_tokens=limit) as model:
            return await run_bp_agent(request, model, draft_only=draft_only)
    except APITimeoutError as error:
        raise CoachError(504, "模型回复超时，请稍后重试。") from error
    except APIError as error:
        raise CoachError(502, "调用模型失败，请检查本地配置、网络及账户额度。") from error
    except (ValueError, ModelRefusalError) as error:
        raise CoachError(502, "本次回答或候选证据未通过校验，请重试。") from error
