"""共用同一份局面与消息，仅在本手允许查询时加载 Agent 图。"""

import asyncio
import json

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import SystemMessage

from ..model.prompts import chat_instructions, model_snapshot
from ..schemas import ChatAnswer, ChatRequest
from ..services.routing import plan_turn
from .replies import text_answer, validate_response


def _load_tool_runner():
    from .graph import run_with_tools

    return run_with_tools


async def run_bp_agent(request: ChatRequest, model: BaseChatModel) -> ChatAnswer:
    policy = plan_turn(request.context, request.messages[-1].content)
    snapshot = await model_snapshot(request.context, include_relations=policy.candidates != "required")
    instructions = chat_instructions(policy, has_evidence="bpEvidence" in snapshot)
    messages = [
        ("user", json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))),
        *((item.role, item.content) for item in request.messages),
    ]
    if not policy.queries:
        reply = await model.ainvoke([SystemMessage(instructions), *messages])
        return text_answer(validate_response(reply))

    run = await asyncio.to_thread(_load_tool_runner)
    return await run(model, request.context, policy, instructions, messages)
