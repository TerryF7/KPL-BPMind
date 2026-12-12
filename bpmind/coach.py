"""网页与命令行共用的问答入口，先处理本地核对，再按需连接模型。"""

import asyncio
from collections.abc import Callable

from .connection import PROVIDER_URLS, CoachError, ModelConnection, model_session, normalize_base_url, probe_connection
from .contracts import Action, BPReference, ChatAnswer, ChatRequest, Context, Hero, HeroId, WireModel
from .local import LaneCheck, local_report
from .routing import local_query

# 保留原有局面和模型连接导出，兼容已有脚本。
__all__ = [
    "Action", "BPReference", "ChatAnswer", "ChatRequest", "Context", "Hero", "HeroId", "WireModel",
    "CoachError", "ModelConnection", "PROVIDER_URLS", "answer", "consult", "normalize_base_url", "probe_connection",
]


async def consult(request: ChatRequest | LaneCheck, connect: Callable[[], ModelConnection]) -> ChatAnswer:
    """网页和 CLI 共享路由，只有自由问答才读取连接。"""
    if isinstance(request, ChatRequest):
        query = local_query(request.messages[-1].content)
        if query is None:
            return await answer(request, connect())
        request = LaneCheck(context=request.context, check=query)
    return ChatAnswer(reply=await asyncio.to_thread(local_report, request))


async def answer(request: ChatRequest, connection: ModelConnection) -> ChatAnswer:
    # 分路核对和 CLI 帮助不需要加载模型 SDK 或编译 Agent。
    from langchain.agents.structured_output import StructuredOutputError
    from langchain_core.exceptions import ModelRefusalError
    from langgraph.errors import GraphRecursionError
    from openai import APIError, APITimeoutError

    from .bp_agent import run_bp_agent

    try:
        async with model_session(connection, max_tokens=1000) as model:
            return await run_bp_agent(request, model)
    except APITimeoutError as error:
        raise CoachError(504, "模型回复超时，请稍后重试。") from error
    except APIError as error:
        raise CoachError(502, "调用模型失败，请检查本地配置、网络及账户额度。") from error
    except (ValueError, StructuredOutputError, ModelRefusalError, GraphRecursionError) as error:
        raise CoachError(502, "本次回答或候选证据未通过校验，请重试。") from error
