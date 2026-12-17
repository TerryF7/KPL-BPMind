"""直答和工具问答共用的模型回复校验。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from langchain_core.messages import AIMessage, BaseMessage

from ..schemas import ChatAnswer

if TYPE_CHECKING:
    from .bindings import BPTurn


class ReplyError(ValueError):
    """只携带可记录的错误码，是否返回本地方案由各入口决定。"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def validate_response(message: BaseMessage, turn: BPTurn | None = None, *, follow_up: bool = False) -> AIMessage:
    """先检查整条响应，再按本手权限核对工具。拒答与正文并存时整条拒收。"""
    if not isinstance(message, AIMessage):
        raise ReplyError("invalid_format")
    meta = message.response_metadata
    if meta.get("normalized_finish_reason") == "refusal" or any(
        isinstance(block, dict) and block.get("type") == "refusal" for block in message.content
    ):
        raise ReplyError("refusal")
    calls = message.tool_calls
    if message.invalid_tool_calls:
        raise ReplyError("invalid_call")
    if meta.get("status") == "incomplete" and not calls:
        details = meta.get("incomplete_details")
        if details is not None and not isinstance(details, dict):
            raise ReplyError("invalid_format")
        reason = (details or {}).get("reason")
        if reason == "max_output_tokens":
            raise ReplyError("output_limit")
        if reason is None:
            raise ReplyError("incomplete_reply")
    if meta.get("status") != "completed":
        raise ReplyError("invalid_format")
    if not calls:
        if turn is not None and not follow_up and turn.policy.required:
            raise ReplyError("invalid_call")
        if not message.text.strip():
            raise ReplyError("empty_reply")
        return message
    if turn is None or follow_up or len(calls) != 1:
        raise ReplyError("invalid_call")
    call = calls[0]
    if not (call["id"] or "").strip():
        raise ReplyError("invalid_call")
    # 先拦截未授权调用。参数由工具中间件在执行前核对，允许一次有界修正。
    turn.require_tool(call["name"])
    return message


def text_answer(message: BaseMessage) -> ChatAnswer:
    if not isinstance(message, AIMessage) or not message.text.strip():
        raise ValueError("模型未返回可显示的回答。")
    return ChatAnswer(reply=message.text.strip())
