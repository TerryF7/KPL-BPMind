"""共用同一份局面与消息，仅在本手允许查询时加载 Agent 图。"""

import asyncio
import json
from time import perf_counter

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import SystemMessage

from ..draft.checks import LaneCheck, local_report
from ..model.prompts import CHOICE_GUIDANCE, chat_instructions, model_snapshot, round_instructions
from ..schemas import ChatAnswer, ChatRequest, Context
from ..services.conversation import preference_note
from ..services.routing import TurnPolicy, draft_question, plan_turn, round_advice
from ..services.telemetry import elapsed, model_request, record
from .replies import missing_advice, text_answer, validate_response


def _load_tool_runner():
    from .graph import run_with_tools

    return run_with_tools


async def _snapshot(request, policy, *, isolated=False):
    start = perf_counter()
    data = await model_snapshot(request.context, include_relations=policy.candidates != "required")
    instructions = chat_instructions(policy, has_evidence="bpEvidence" in data)
    if "choiceEvidence" in data:
        instructions += "\n" + CHOICE_GUIDANCE
    if not isolated:
        instructions += "\n" + preference_note(request)
    record("snapshot", "ok", kind="context", ms=elapsed(start))
    return instructions, ("user", json.dumps(data, ensure_ascii=False, separators=(",", ":")))


async def _direct(model, instructions, messages, *, round_position: Context | None = None):
    reply = await model_request(lambda: model.ainvoke([SystemMessage(instructions), *messages]))
    try:
        return text_answer(validate_response(reply))
    except ValueError:
        if getattr(reply, "tool_calls", None) or getattr(reply, "invalid_tool_calls", None):
            record("validate", "blocked", kind="plan", reason="invalid_call")
        elif round_position is not None and (reason := missing_advice(reply)):
            record("answer", "partial", kind="answer", reason=reason)
            start = perf_counter()
            check = LaneCheck(context=round_position, check="fit" if round_position.kind == "pick" else "lineups")
            report = await asyncio.to_thread(local_report, check)
            record("local_check", "ok", ms=elapsed(start))
            return ChatAnswer(reply="【本轮推荐未完成】模型未给出完整建议，以下仅为本地分路核对。\n" + report)
        raise


async def _draft_only(model, request, clause):
    # 不再对本手子句重新路由，即使含有“搭配”或另一届赛事，也没有查询权限。
    instructions, snapshot = await _snapshot(request, TurnPolicy("none", (), "none"), isolated=True)
    return await _direct(model, instructions, [snapshot, ("user", "仅按当前局面给出本手建议。" + clause)])


async def run_bp_agent(request: ChatRequest, model: BaseChatModel, *, draft_only=False) -> ChatAnswer:
    question = request.messages[-1].content
    if draft_only:
        return await _draft_only(model, request, question)
    previous = request.messages[-2].review if len(request.messages) > 1 else None
    policy = plan_turn(request.context, question, previous)
    if policy.history == "analytics":
        run = await asyncio.to_thread(_load_tool_runner)
        from .review import REVIEW_PROMPT

        messages = []
        if previous:
            if len(request.messages) >= 3 and request.messages[-3].role == "user":
                messages.append(("user", request.messages[-3].content))
            messages.append(("assistant", "上次查询范围 " + previous.model_dump_json(exclude_none=True)))
        messages.append(("user", question))
        review = await run(model, request.context, policy, REVIEW_PROMPT, messages)
        # 第二个请求不接收整届报告或先前复盘内容，也不开放工具。
        if current := draft_question(question):
            answer = await _draft_only(model, request, current)
            review.reply += "\n\n【本手建议】\n" + answer.reply
        return review
    instructions, snapshot = await _snapshot(request, policy)
    if not policy.queries and round_advice(question):
        # 快捷问题不依赖先前问答，避免把上一条分路名单当成本轮候选限制。
        # _snapshot 已保留显式偏好。
        return await _direct(model, instructions + "\n" + round_instructions(request.context),
                             [snapshot, ("user", question)], round_position=request.context)
    # 本手和时间受限的回放都排除整个复盘问答对。兼容旧客户端只做过滤，不解析标题。
    omitted = {j for i, item in enumerate(request.messages)
               if item.role == "assistant" and (item.review or item.content.startswith("【赛事复盘 · "))
               for j in (i - 1, i)}
    messages = [snapshot,
                *((item.role, item.content) for i, item in enumerate(request.messages) if i not in omitted)]
    if not policy.queries:
        return await _direct(model, instructions, messages)

    run = await asyncio.to_thread(_load_tool_runner)
    return await run(model, request.context, policy, instructions, messages)
