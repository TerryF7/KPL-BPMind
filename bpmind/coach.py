"""本地 HTTP 服务和命令行共用的模型连接、错误处理与问答入口。"""

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from langchain.agents.structured_output import StructuredOutputError
from langchain_core.exceptions import ModelRefusalError
from langchain_openai import ChatOpenAI
from langgraph.errors import GraphRecursionError
from langsmith import tracing_context
from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError, AsyncOpenAI

from .bp_agent import run_bp_agent
from .contracts import Action, BPReference, ChatAnswer, ChatRequest, Context, Hero, HeroId, WireModel
from .local import LaneCheck, local_report
from .routing import local_query

# 保留使用旧入口构造局面的脚本，项目内部直接依赖 contracts。
__all__ = [
    "Action", "BPReference", "ChatAnswer", "ChatRequest", "Context", "Hero", "HeroId", "WireModel",
    "CoachError", "ModelConnection", "PROVIDER_URLS", "answer", "consult", "normalize_base_url", "probe_connection",
]


class CoachError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


PROVIDER_URLS = {
    "openai": "https://api.openai.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
}


def normalize_base_url(raw: str) -> str:
    if not isinstance(raw, str) or not re.fullmatch(r"[!-~]{1,512}", raw):
        raise ValueError("invalid base url")
    parsed = urlsplit(raw)
    try:
        port = parsed.port
    except ValueError as error:
        raise ValueError("invalid base url") from error
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or (port is not None and not 1 <= port <= 65535)):
        raise ValueError("invalid base url")
    path = parsed.path.rstrip("/")
    if ".." in path.split("/"):
        raise ValueError("invalid base url")
    host = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
    default_port = 443 if parsed.scheme == "https" else 80
    netloc = f"{host}:{port}" if port is not None and port != default_port else host
    return f"{parsed.scheme}://{netloc}{path}"


@dataclass(frozen=True)
class ModelConnection:
    provider: str
    model: str
    api_key: str = field(repr=False)
    base_url: str | None = None

    def __post_init__(self) -> None:
        resolved = normalize_base_url(self.base_url) if self.base_url is not None else PROVIDER_URLS[self.provider]
        object.__setattr__(self, "base_url", resolved)

    @property
    def endpoint(self) -> str:
        return self.base_url or PROVIDER_URLS[self.provider]

    def client(self) -> AsyncOpenAI:
        client = AsyncOpenAI(api_key=self.api_key, base_url=self.endpoint,
                             default_headers={"Authorization": f"Bearer {self.api_key}"},
                             timeout=25.0, max_retries=0)
        # The machine's OpenAI organization and project belong to its environment key.
        client.organization = None
        client.project = None
        return client

    def chat_model(self, client: AsyncOpenAI, *, max_tokens: int) -> ChatOpenAI:
        # An async credential provider keeps LangChain from opening a second, sync client.
        async def panel_key() -> str:
            return self.api_key

        return ChatOpenAI(
            model=self.model, api_key=panel_key, base_url=self.endpoint,
            root_async_client=client, async_client=client.chat.completions,
            use_responses_api=True, output_version="responses/v1", store=False,
            max_tokens=max_tokens,
        )


async def probe_connection(connection: ModelConnection) -> None:
    try:
        async with connection.client() as client:
            # OpenRouter lists its models publicly. Its current-key endpoint requires authentication.
            openai = connection.provider == "openai"
            metadata = await client.get("/models" if openai else "/key", cast_to=object)
        if not isinstance(metadata, dict) or not isinstance(metadata.get("data"), list if openai else dict):
            raise CoachError(502, "服务商未返回有效的认证端点响应。")
    except APITimeoutError as error:
        raise CoachError(504, "服务商响应超时，请稍后重试。") from error
    except APIConnectionError as error:
        raise CoachError(502, "无法连接服务商，请检查 API 地址和本机网络。") from error
    except APIStatusError as error:
        messages = {
            400: "服务商拒绝了连接检查，请核对 API 地址、服务商和密钥。",
            401: "API Key 无效，请检查密钥是否属于所选服务商。",
            402: "服务商账户余额不足。",
            403: "认证端点拒绝访问，请检查 API Key 的权限。",
            404: "无法访问认证端点，请检查 API 地址、服务商与网络。",
            429: "服务商限流或额度不足，请检查账户后重试。",
        }
        raise CoachError(502, messages.get(error.status_code, "服务商暂时无法完成测试，请稍后重试。")) from error
    except APIError as error:
        raise CoachError(502, "服务商返回了无法识别的响应。") from error


async def consult(request: ChatRequest | LaneCheck, connect: Callable[[], ModelConnection]) -> ChatAnswer:
    """网页和 CLI 共享路由，只有自由问答才读取连接。"""
    if isinstance(request, ChatRequest):
        query = local_query(request.messages[-1].content)
        if query is None:
            return await answer(request, connect())
        request = LaneCheck(context=request.context, check=query)
    return ChatAnswer(reply=await asyncio.to_thread(local_report, request))


async def answer(request: ChatRequest, connection: ModelConnection) -> ChatAnswer:
    try:
        with tracing_context(enabled=False):
            async with connection.client() as client:
                model = connection.chat_model(client, max_tokens=1000)
                return await run_bp_agent(request, model)
    except APITimeoutError as error:
        raise CoachError(504, "模型回复超时，请稍后重试。") from error
    except APIError as error:
        raise CoachError(502, "调用模型失败，请检查本地配置、网络及账户额度。") from error
    except (ValueError, StructuredOutputError, ModelRefusalError, GraphRecursionError) as error:
        raise CoachError(502, "本次回答或候选证据未通过校验，请重试。") from error
