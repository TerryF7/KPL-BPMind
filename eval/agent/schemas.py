"""题面与预期分离，落盘轨迹只保留离线判定所需的投影。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from bpmind.schemas import Context

Suite = Literal["synthetic", "review", "replay"]
Status = Literal["ok", "invalid", "timeout", "provider", "incomplete", "interrupted", "budget"]
Scalar = str | int | bool | None


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Turn(Record):
    question: str = Field(min_length=1)
    context: Context
    route: Literal["local", "direct", "agent", "review", "mixed"]
    allowed: list[str] = []
    required: bool = False
    tool: str | None = None
    args: dict[str, Scalar] = {}
    facts: dict[str, str] = {}
    scope: dict[str, Scalar] = {}
    contains: list[str] = []
    recommendation: bool = False
    reference_games: int | None = None
    reply: str = ""
    fault: str | None = None
    expected_status: Status = "ok"

    @property
    def max_calls(self) -> int:
        return {"local": 0, "direct": 1, "agent": 2, "review": 2, "mixed": 3}[self.route]


class Case(Record):
    id: str = Field(pattern=r"^[a-zA-Z0-9_.-]+$")
    suite: Suite
    turns: list[Turn] = Field(min_length=1)


class Manifest(Record):
    version: Literal[1] = 1
    run: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    mode: Literal["mock", "live"]
    suite: Literal["all", "synthetic", "review", "replay"] = "all"
    model: str
    code: str
    prompts: str
    dataset: str
    plan: str
    created: str
    revision: str = ""
    provider: str = ""
    tasks: int = 0
    turns: int = 0
    choice: bool = False
    budget: int | None = None


class Attempt(Record):
    name: str
    args: dict[str, Scalar] = {}
    call_id: str = ""


class Execution(Record):
    name: str
    call_id: str = ""
    status: Literal["started", "success", "error"] = "started"


class TokenUsage(Record):
    """只保存供应商报告的数值。缓存已含在输入中，推理已含在输出中。"""

    input: int = Field(ge=0)
    output: int = Field(ge=0)
    cached: int | None = Field(default=None, ge=0)
    reasoning: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def subsets(self):
        if (self.cached or 0) > self.input or (self.reasoning or 0) > self.output:
            raise ValueError("用量分项超出总数")
        return self


class ModelCall(Record):
    tools: list[str] = []
    required: bool = False
    snapshot: bool = False
    snapshot_matches: bool | None = None
    has_result: bool = False
    prior_scope: bool = False
    isolated: bool = True
    attempts: list[Attempt] = []
    tokens: int | None = Field(default=None, ge=0)
    usage: TokenUsage | None = None


class RuntimeStep(Record):
    step: str
    status: str
    kind: str
    ms: int
    retry: int
    deps: list[str]
    refs: list[int]
    tokens: int | None = None
    reason: str | None = None
    callId: str | None = Field(default=None, pattern=r"^[a-f0-9]{16}$")


class RuntimeTrace(Record):
    traceId: str = Field(pattern=r"^[a-f0-9]{32}$")
    route: str
    status: str
    ms: int
    steps: list[RuntimeStep]
    budget: dict[Literal["ms", "requests", "steps", "tokens"], int | None]


class Observation(Record):
    """不落盘原始消息、模型响应、异常正文或连接信息。"""

    case_id: str
    turn: int = Field(ge=1)
    status: Status
    ms: int | None = Field(default=None, ge=0)
    connected: bool = False
    runtime: RuntimeTrace | None = None
    calls: list[ModelCall] = []
    executions: list[Execution] = []
    citation: str | None = None
    example: str | None = None
    selected: list[int] | None = None
    evidence_id: str | None = None
    heroes: list[str] | None = None
    display_ok: bool | None = None
    lane: str | None = None
    unknown_lanes: int | None = None
    scope: dict[str, Scalar] = {}
    # 标签与数值均取本地工具，回复只记逐行匹配情况。
    facts: list[tuple[str, str]] = []
    shown: list[int] = []
    contains: list[bool] = []
    answered: bool = False
    recommendation_ids: list[str] = []
    reference_ok: bool | None = None
    history_ok: bool | None = None

    @model_validator(mode="after")
    def valid_indices(self):
        if any(not 0 <= i < len(self.facts) for i in self.shown):
            raise ValueError("展示行超出证据范围")
        return self


class Score(Record):
    case_id: str
    suite: Suite
    turn: int
    question: str
    status: str
    metrics: dict[str, bool | int | float | None]
    failures: list[str] = []
