"""共用同一份局面与消息，仅在本手允许查询时加载 Agent 图。"""

import asyncio
import json

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import SystemMessage

from ..model.prompts import CHOICE_GUIDANCE, chat_instructions, model_snapshot
from ..schemas import ChatAnswer, ChatRequest
from ..services.routing import TurnPolicy, draft_question, plan_turn
from .replies import text_answer, validate_response


def _load_tool_runner():
    from .graph import run_with_tools

    return run_with_tools


async def run_bp_agent(request: ChatRequest, model: BaseChatModel) -> ChatAnswer:
    question = request.messages[-1].content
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
            draft = await model_snapshot(request.context)
            guidance = chat_instructions(TurnPolicy("none", (), "none"), has_evidence="bpEvidence" in draft)
            if "choiceEvidence" in draft:
                guidance += "\n" + CHOICE_GUIDANCE
            answer = await model.ainvoke([SystemMessage(guidance),
                                         ("user", json.dumps(draft, ensure_ascii=False)),
                                         ("user", "仅按当前局面给出本手建议。" + current)])
            review.reply += "\n\n【本手建议】\n" + text_answer(validate_response(answer)).reply
        return review
    snapshot = await model_snapshot(request.context, include_relations=policy.candidates != "required")
    instructions = chat_instructions(policy, has_evidence="bpEvidence" in snapshot)
    if "choiceEvidence" in snapshot:
        instructions += "\n" + CHOICE_GUIDANCE
    # 本手和时间受限的回放都排除整个复盘问答对。兼容旧客户端只做过滤，不解析标题。
    omitted = {j for i, item in enumerate(request.messages)
               if item.role == "assistant" and (item.review or item.content.startswith("【赛事复盘 · "))
               for j in (i - 1, i)}
    messages = [("user", json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))),
                *((item.role, item.content) for i, item in enumerate(request.messages) if i not in omitted)]
    if not policy.queries:
        reply = await model.ainvoke([SystemMessage(instructions), *messages])
        return text_answer(validate_response(reply))

    run = await asyncio.to_thread(_load_tool_runner)
    return await run(model, request.context, policy, instructions, messages)
