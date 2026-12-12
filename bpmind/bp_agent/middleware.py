"""首轮只允许本手的一次查询，拿到结果后只允许回答或引用。"""

from langchain.agents.middleware import ModelRequest, wrap_model_call
from langchain.agents.structured_output import ProviderStrategy
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage

from .bindings import BPTurn


def _follow_up(request: ModelRequest[BPTurn], result: ToolMessage) -> ModelRequest[BPTurn]:
    if result.status != "success":
        raise ValueError("缺少本次工具查询结果。")
    spec = request.runtime.context.require_tool(result.name)
    return request.override(
        tools=[], system_message=SystemMessage(spec.reply_instructions),
        response_format=ProviderStrategy(spec.reply_schema, strict=True) if spec.reply_schema else None,
    )


def _validate_call(message: AIMessage, turn: BPTurn, *, follow_up: bool) -> None:
    calls = message.tool_calls
    if not calls:
        if not follow_up and turn.policy.candidates == "required":
            raise ValueError("模型未调用本手候选工具。")
        return
    if follow_up or len(calls) != 1:
        raise ValueError("每次咨询最多查询一次。")
    call = calls[0]
    if not (call["id"] or "").strip():
        raise ValueError("工具调用编号无效。")
    turn.validate_query(call["name"], call["args"])


@wrap_model_call
async def restrict_to_bp_turn(request: ModelRequest[BPTurn], handler):
    turn = request.runtime.context
    last = request.messages[-1]
    if isinstance(last, ToolMessage):
        request = _follow_up(request, last)
    elif request.tools:
        request = request.override(
            tool_choice="required" if turn.policy.candidates == "required" else "auto",
            model_settings={"parallel_tool_calls": False, "strict": True, "include": ["reasoning.encrypted_content"]},
        )
    response = await handler(request)
    message = response.result[0]
    if (not isinstance(message, AIMessage) or message.response_metadata.get("status") != "completed"
            or message.invalid_tool_calls):
        raise ValueError("模型回答不完整或工具参数无效。")
    _validate_call(message, turn, follow_up=isinstance(last, ToolMessage))
    return response
