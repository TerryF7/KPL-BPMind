"""本地模型连接、认证检查及单次请求的客户端生命周期。"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from importlib import import_module
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from langchain_openai import ChatOpenAI
    from openai import AsyncOpenAI


class CoachError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


PROVIDER_URLS = {
    "openai": "https://api.openai.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "deepseek": "https://api.deepseek.com",
    "qwen": "https://maas.qianwenaiapi.com/compatible-mode/v1",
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

    @property
    def review_effort(self) -> str | None:
        """仅对已知端点的短评审关闭思考，避免推理占满结构化输出额度。"""
        if self.endpoint == PROVIDER_URLS["qwen"] and self.model in {"deepseek-v4.1-flash-1214", "qwen4-max"}:
            return "none"
        if self.endpoint == PROVIDER_URLS["deepseek"] and self.model in {"deepseek-flash", "deepseek-v4-pro"}:
            return "none"
        return None

    def client(self) -> AsyncOpenAI:
        from openai import AsyncOpenAI

        client = AsyncOpenAI(api_key=self.api_key, base_url=self.endpoint,
                             default_headers={"Authorization": f"Bearer {self.api_key}"},
                             timeout=25.0, max_retries=0)
        # The machine's OpenAI organization and project belong to its environment key.
        client.organization = None
        client.project = None
        return client

    def chat_model(self, client: AsyncOpenAI, *, max_tokens: int) -> ChatOpenAI:
        from langchain_openai import ChatOpenAI

        # An async credential provider keeps LangChain from opening a second, sync client.
        async def panel_key() -> str:
            return self.api_key

        return ChatOpenAI(
            model=self.model, api_key=panel_key, base_url=self.endpoint,
            root_async_client=client, async_client=client.chat.completions,
            use_responses_api=True, output_version="responses/v1", store=False,
            max_tokens=max_tokens,
        )


async def prepare_model() -> None:
    """在工作线程导入模型依赖，客户端仍归本次请求所有。"""
    def load() -> None:
        import_module("langchain_openai")
        # SDK 在首次访问 client.chat 和 client.responses 时才加载这两组资源。
        import_module("openai.resources.chat")
        import_module("openai.resources.responses")

    await asyncio.to_thread(load)


@asynccontextmanager
async def model_session(connection: ModelConnection, *, max_tokens: int) -> AsyncIterator[ChatOpenAI]:
    """每次请求独享客户端，正常结束、异常或取消时均释放。"""
    from langsmith import tracing_context

    with tracing_context(enabled=False):
        async with connection.client() as client:
            yield connection.chat_model(client, max_tokens=max_tokens)


async def probe_connection(connection: ModelConnection) -> None:
    await asyncio.to_thread(import_module, "openai")
    from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError

    try:
        async with connection.client() as client:
            # OpenRouter lists its models publicly. Its current-key endpoint requires authentication.
            router = connection.provider == "openrouter"
            metadata = await client.get("/key" if router else "/models", cast_to=object)
        if not isinstance(metadata, dict) or not isinstance(metadata.get("data"), dict if router else list):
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
