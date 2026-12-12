"""按已确认的局面生成候选和阵容估计，服务端核对输出。"""

import json
from typing import Annotated, Literal, Self

from langchain_core.messages import HumanMessage, SystemMessage
from langsmith import tracing_context
from openai import APIError, APITimeoutError
from pydantic import Field, StringConstraints, model_validator

from .coach import Action, BestOf, CoachError, Context, Hero, HeroId, ModelConnection, Name, WireModel, is_blind_decider
from .prompts import DRAFT_GUIDANCE, RELATION_GUIDANCE, model_snapshot


class FinishedPosition(WireModel):
    game: int = Field(ge=1, le=9)
    turn: Literal[21]
    best_of: BestOf
    global_bp: bool = Field(alias="globalBP")
    game_version: Name
    history: list[Action] = Field(min_length=20, max_length=20)
    legal_heroes: list[Hero] = Field(max_length=0)


class AnalysisRequest(WireModel):
    context: Context | FinishedPosition
    recommendations: bool
    win_estimate: bool

    @model_validator(mode="after")
    def check_position(self) -> Self:
        position = self.context
        if not self.recommendations and not self.win_estimate:
            raise ValueError("请至少启用一项分析。")
        if position.game > position.best_of or is_blind_decider(position.best_of, position.game, position.global_bp):
            raise ValueError("仅支持普通局已公开的禁选。")
        played = {a.hero_id for a in position.history}
        if len(played) != len(position.history) or any(h.id in played for h in position.legal_heroes):
            raise ValueError("已禁选英雄与合法池不一致。")
        return self


Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
Percent = Annotated[int, Field(ge=0, le=100)]


class Recommendation(WireModel):
    hero_id: HeroId
    reason: Reason


class ModelEstimate(WireModel):
    blue: Percent
    reason: Reason


class ModelAnalysis(WireModel):
    recommendations: list[Recommendation] = Field(max_length=5)
    win_estimate: ModelEstimate | None


class WinEstimate(ModelEstimate):
    red: Percent


class BPAnalysis(WireModel):
    recommendations: list[Recommendation]
    win_estimate: WinEstimate | None


INSTRUCTIONS = (
    "你是王者荣耀职业 BP 助手。context 是本局已确认的局面，用简洁中文作答。\n"
    f"{DRAFT_GUIDANCE}\n"
    "recommendations 开启时，按优先级给出 3 至 5 个不同的合法英雄 ID，不足 3 名则全部给出。"
    "各项是本手的独立备选，不能互当队友。每项用一句话说明补位、配合或反制的具体收益或风险。"
    "关闭时返回空列表。\n"
    "winEstimate 开启时，仅按已确认的禁选估计蓝方胜率，填 0 到 100 的整数百分比。"
    "不得计入推荐、历史禁选频率或假想的后续行动。指出关键配合、对位风险或信息局限。"
    "双方实力和熟练度未知，证据不足时接近均势，不编造统计、校准结果或选手数据。"
    "关闭时返回 null。"
)


async def analyze(request: AnalysisRequest, connection: ModelConnection) -> BPAnalysis:
    position = request.context
    candidates = {hero.id for hero in position.legal_heroes}
    recommend = request.recommendations and bool(candidates)
    estimate = request.win_estimate and any(action.kind == "pick" for action in position.history)
    if not (recommend or estimate):
        return BPAnalysis(recommendations=[], winEstimate=None)

    # For a forecast alone the provider needs confirmed picks and bans, not the entire hero catalogue.
    snapshot = await model_snapshot(position, include_candidates=recommend)
    payload = {"context": snapshot, "recommendations": recommend, "winEstimate": estimate}
    instructions = INSTRUCTIONS
    if "bpEvidence" in snapshot:
        instructions += "\n" + RELATION_GUIDANCE
    try:
        with tracing_context(enabled=False):
            async with connection.client() as client:
                model = connection.chat_model(client, max_tokens=1200)
                structured = model.with_structured_output(
                    ModelAnalysis, method="json_schema", strict=True, include_raw=True,
                )
                response = await structured.ainvoke([
                    SystemMessage(content=instructions),
                    HumanMessage(content=json.dumps(payload, ensure_ascii=False)),
                ])
        if response["raw"].response_metadata.get("status") != "completed":
            raise CoachError(502, "模型未完成本手分析，请重试或切换模型。")
        result = response["parsed"]
        if not isinstance(result, ModelAnalysis):
            raise CoachError(502, "模型返回的分析格式无效，请重试。")
    except APITimeoutError as error:
        raise CoachError(504, "模型分析超时，请稍后重试。") from error
    except APIError as error:
        raise CoachError(502, "模型分析失败，请检查模型是否支持结构化输出及账户额度。") from error
    except ValueError as error:
        raise CoachError(502, "模型返回的分析格式无效，请重试。") from error

    choices = [entry.hero_id for entry in result.recommendations]
    count = len(candidates) if recommend else 0
    if (not min(3, count) <= len(choices) <= min(5, count) or len(set(choices)) != len(choices)
            or not candidates.issuperset(choices)):
        raise CoachError(502, "推荐名单与本手合法英雄不一致，请重试。")
    forecast = result.win_estimate
    if (forecast is not None) != estimate:
        raise CoachError(502, "模型返回的胜率与本次请求不符，请重试。")
    win = WinEstimate(blue=forecast.blue, red=100 - forecast.blue, reason=forecast.reason) if forecast else None
    return BPAnalysis(recommendations=result.recommendations, winEstimate=win)
