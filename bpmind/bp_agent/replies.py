"""直答和工具问答共用的模型回复校验。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from langchain_core.messages import AIMessage, BaseMessage

from ..contracts import ChatAnswer

if TYPE_CHECKING:
    from .bindings import BPTurn


def validate_response(message: BaseMessage, turn: BPTurn | None = None, *, follow_up: bool = False) -> AIMessage:
    """未提供工具上下文时，只接受直接回答。"""
    if (not isinstance(message, AIMessage) or message.response_metadata.get("status") != "completed"
            or message.invalid_tool_calls):
        raise ValueError("模型回答不完整或工具参数无效。")
    calls = message.tool_calls
    if not calls:
        if turn is not None and not follow_up and turn.policy.candidates == "required":
            raise ValueError("模型未调用本手候选工具。")
        return message
    if turn is None:
        raise ValueError("本手未开放查询。")
    if follow_up or len(calls) != 1:
        raise ValueError("每次咨询最多查询一次。")
    call = calls[0]
    if not (call["id"] or "").strip():
        raise ValueError("工具调用编号无效。")
    turn.validate_query(call["name"], call["args"])
    return message


def text_answer(message: BaseMessage) -> ChatAnswer:
    if not isinstance(message, AIMessage) or not message.text.strip():
        raise ValueError("模型未返回可显示的回答。")
    return ChatAnswer(reply=message.text.strip())
