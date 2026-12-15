"""共用同一份局面与消息，仅在本手允许查询时加载 Agent 图。"""

import asyncio
import json
from dataclasses import replace
from time import perf_counter

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import SystemMessage

from ..draft.decision import decision
from ..draft.lanes import double_pick
from ..model.round import RoundChoice, round_model, selected_plan
from ..model.prompts import (
    CHOICE_GUIDANCE, DETAIL_INSTRUCTIONS, chat_instructions, decision_instructions, model_snapshot, phase_guidance,
)
from ..schemas import ChatAnswer, ChatRequest
from ..services.conversation import preference_note
from ..services.routing import TurnPolicy, detailed_advice, draft_question, plan_turn, report_draws, round_advice, tactical_advice
from ..services.telemetry import elapsed, model_request, record
from .replies import missing_advice, text_answer, validate_response


def _load_tool_runner():
    from .graph import run_with_tools

    return run_with_tools


async def _snapshot(request, policy, *, isolated=False):
    start = perf_counter()
    position = request.context
    plan = None
    if policy.candidates == "none" and policy.history == "none":
        plan = await asyncio.to_thread(decision, position)
    data = await model_snapshot(position, include_relations=policy.candidates != "required", plan=plan)
    instructions = chat_instructions(policy, has_evidence="bpEvidence" in data)
    if plan is not None:
        instructions += "\n" + phase_guidance(position)
    if "choiceEvidence" in data:
        instructions += "\n" + CHOICE_GUIDANCE
    if not isolated:
        instructions += "\n" + preference_note(request)
    record("snapshot", "ok", kind="context", ms=elapsed(start))
    return instructions, ("user", json.dumps(data, ensure_ascii=False, separators=(",", ":")))


async def _direct(model, instructions, messages):
    reply = await model_request(lambda: model.ainvoke([SystemMessage(instructions), *messages]))
    try:
        return text_answer(validate_response(reply))
    except ValueError:
        if getattr(reply, "tool_calls", None) or getattr(reply, "invalid_tool_calls", None):
            record("validate", "blocked", kind="plan", reason="invalid_call")
        raise


async def _strategy(model, request, question, *, isolated=False):
    plan = await asyncio.to_thread(decision, request.context)
    record("decision", "ok", kind="plan")
    if not plan.options:
        return ChatAnswer(reply=plan.source)
    snapshot = await model_snapshot(request.context, plan=plan)
    instructions = decision_instructions(DETAIL_INSTRUCTIONS, request.context, snapshot)
    if not isolated:
        instructions += "\n" + preference_note(request)
    messages = [SystemMessage(instructions), ("user", json.dumps(snapshot, ensure_ascii=False)), ("user", question)]
    structured = round_model(model)
    raw = await model_request(lambda: structured.ainvoke(messages))
    reason = missing_advice(raw)
    if not reason:
        validate_response(raw)
        if raw.response_metadata.get("normalized_finish_reason") == "refusal" or any(
            isinstance(b, dict) and b.get("type") == "refusal" for b in raw.content
        ):
            raise ValueError("模型拒绝回答")
        try:
            selected = selected_plan(plan, RoundChoice.model_validate_json(raw.text))
        except ValueError:
            reason = "invalid_answer"
        else:
            return ChatAnswer(reply=selected.render())
    record("answer", "partial", kind="answer", reason=reason)
    record("local_check", "ok")
    return ChatAnswer(reply="【模型建议未通过核对，以下为本地方案】\n" + plan.render())


async def _draft_only(model, request, clause):
    if double_pick(request.context) or detailed_advice(clause) or request.context.lane_sample is not None:
        return await _strategy(model, request, clause, isolated=True)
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
                if policy.repeat and policy.report_draws is None:
                    policy = replace(policy, report_draws=report_draws(request.messages[-3].content))
            messages.append(("assistant", "上次查询范围 " + previous.model_dump_json(exclude_none=True)))
        messages.append(("user", question))
        review = await run(model, request.context, policy, REVIEW_PROMPT, messages)
        # 第二个请求不接收整届报告或先前复盘内容，也不开放工具。
        if current := draft_question(question):
            answer = await _draft_only(model, request, current)
            review.reply += "\n\n【本手建议】\n" + answer.reply
        return review
    if (round_advice(question) or detailed_advice(question)
            or (tactical_advice(question) and policy.candidates != "required")
            or ((double_pick(request.context) or request.context.lane_sample is not None)
                and any(word in question for word in ("推荐", "建议", "怎么选", "怎么禁", "拿谁", "选谁", "禁谁"))
                and policy.candidates != "required")):
        return await _strategy(model, request, question)
    instructions, snapshot = await _snapshot(request, policy)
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
