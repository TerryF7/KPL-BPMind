"""本地 HTTP 服务和命令行共用的只读问答。"""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import re
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from langchain.agents.structured_output import StructuredOutputError
from langchain_core.exceptions import ModelRefusalError
from langchain_openai import ChatOpenAI
from langgraph.errors import GraphRecursionError
from langsmith import tracing_context
from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError, AsyncOpenAI
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from pydantic.alias_generators import to_camel

from data.kpl_dataset.release.bp_relations import MAX_DAYS

from .tools.legal_heroes import ChatAnswer

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
HeroId = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,9}$")]
MatchId = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,32}$")]
ISODate = Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
REFERENCE_WINDOW = timedelta(days=MAX_DAYS)
Side = Literal["blue", "red"]
Kind = Literal["ban", "pick"]
BestOf = Literal[1, 3, 5, 7, 9]


def is_blind_decider(best_of: BestOf, game: int, global_bp: bool) -> bool:
    return game == best_of and (best_of == 9 or (best_of == 7 and global_bp))


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", alias_generator=to_camel, strict=True)


class Action(WireModel):
    side: Side
    kind: Kind
    hero_id: HeroId
    hero: Name
    roles: list[Name] | None = Field(default=None, max_length=12)
    lanes: list[Name] | None = Field(default=None, max_length=12)


class Hero(WireModel):
    id: HeroId
    name: Name
    roles: list[Name] = Field(max_length=12)
    lanes: list[Name] = Field(default_factory=list, max_length=12)


class BPReference(WireModel):
    """按上海日期取 [start, before) 内的参考系列赛，决策当日不纳入。"""

    decision_date: ISODate
    league_id: Literal["20260001", "20260003", "20260004"] | None = None
    start: ISODate | None = None
    before: ISODate | None = None
    match_ids: list[MatchId] | None = Field(default=None, min_length=1, max_length=256)

    @property
    def since(self) -> date:
        if self.start is not None:
            return date.fromisoformat(self.start)
        return date.fromisoformat(self.decision_date) - REFERENCE_WINDOW

    @property
    def cutoff(self) -> date:
        return date.fromisoformat(self.before or self.decision_date)

    @property
    def live(self) -> bool:
        # 全库分路工具无法限定到参考系列赛，回放时不能开放。
        return (self.league_id is None and self.start is None and self.before is None
                and self.cutoff == datetime.now(ZoneInfo("Asia/Shanghai")).date())

    @model_validator(mode="after")
    def check_scope(self) -> Self:
        decision = date.fromisoformat(self.decision_date)
        if decision > datetime.now(ZoneInfo("Asia/Shanghai")).date():
            raise ValueError("决策日期不能晚于上海今日。")
        if (decision < date.min + REFERENCE_WINDOW
                or not decision - REFERENCE_WINDOW <= self.since < self.cutoff <= decision):
            raise ValueError(f"参考范围须在决策日前 {MAX_DAYS} 天内，起始日须早于截止日。")
        if self.match_ids is not None and self.league_id is None:
            raise ValueError("指定参考系列赛时须同时指定赛事。")
        return self


class Context(WireModel):
    game: int = Field(ge=1, le=9)
    turn: int = Field(ge=1, le=20)
    side: Side
    team: Literal["A", "B"]
    kind: Kind
    phase: Name
    history: list[Action] = Field(max_length=19)
    legal_heroes: list[Hero] = Field(max_length=256)
    best_of: BestOf
    global_bp: bool = Field(alias="globalBP")
    game_version: Name
    bp_reference: BPReference | None = None

    @model_validator(mode="after")
    def check_position(self) -> Self:
        if is_blind_decider(self.best_of, self.game, self.global_bp):
            raise ValueError("巅峰对决不向模型发送盲选局面。")
        if self.game > self.best_of or self.turn != len(self.history) + 1:
            raise ValueError("手数或局号与已确认局面不符。")
        if len({hero.id for hero in self.legal_heroes}) != len(self.legal_heroes):
            raise ValueError("候选英雄 ID 不可重复。")
        return self


class Message(WireModel):
    role: Literal["user", "assistant"]
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class ChatRequest(WireModel):
    context: Context
    messages: list[Message] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def ends_with_question(self) -> Self:
        if self.messages[-1].role != "user":
            raise ValueError("对话应以用户问题结束。")
        return self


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


async def answer(request: ChatRequest, connection: ModelConnection) -> ChatAnswer:
    from .bp_agent import run_bp_agent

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
