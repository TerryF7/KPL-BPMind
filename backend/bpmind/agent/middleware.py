"""首轮只允许本手的一次查询，拿到结果后只允许回答或引用。"""

from langchain.agents.middleware import ModelRequest, wrap_model_call
from langchain.agents.structured_output import ProviderStrategy
from langchain_core.messages import SystemMessage, ToolMessage

from .bindings import BPTurn
from .replies import validate_response


def _follow_up(request: ModelRequest[BPTurn], result: ToolMessage) -> ModelRequest[BPTurn]:
    if result.status != "success":
        raise ValueError("缺少本次工具查询结果。")
    spec = request.runtime.context.require_tool(result.name)
    return request.override(
        tools=[], system_message=SystemMessage(spec.reply_instructions),
        response_format=ProviderStrategy(spec.reply_schema, strict=True) if spec.reply_schema else None,
    )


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
    validate_response(response.result[0], turn, follow_up=isinstance(last, ToolMessage))
    return response
