"""按已确认的局面生成候选和阵容估计，服务端核对输出。"""

import asyncio
import json
import logging
from datetime import datetime
from typing import Annotated, Self
from zoneinfo import ZoneInfo

from pydantic import Field, StringConstraints, model_validator

from kpl_core.rules import blocked_by_pick
from ..history.lanes import with_match_lanes
from ..model.connection import CoachError, ModelConnection, model_session, prepare_model
from ..model.prompts import CHOICE_GUIDANCE, DRAFT_GUIDANCE, RELATION_GUIDANCE, model_snapshot
from ..schemas import Context, FinishedPosition, HeroId, WireModel


TeamId = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,9}$")]


class Matchup(WireModel):
    blue_team_id: TeamId | None = None
    red_team_id: TeamId | None = None
    blue_spent: list[HeroId] = Field(default_factory=list, max_length=40)
    red_spent: list[HeroId] = Field(default_factory=list, max_length=40)


class AnalysisRequest(WireModel):
    context: Context | FinishedPosition
    recommendations: bool
    win_estimate: bool
    matchup: Matchup = Field(default_factory=Matchup)

    @model_validator(mode="after")
    def check_features(self) -> Self:
        if not self.recommendations and not self.win_estimate:
            raise ValueError("请至少启用一项分析。")
        if self.needs_forecast:
            ref = self.context.bp_reference if isinstance(self.context, Context) else None
            if ref is not None and not ref.live:
                raise ValueError("胜率预测仅支持当前模拟，不支持历史回放。")
            m = self.matchup
            if m.blue_team_id and m.blue_team_id == m.red_team_id:
                raise ValueError("双方不能选择同一战队。")
            expected = 5 * (self.context.game - 1) if self.context.global_bp else 0
            for side, heroes in (("blue", m.blue_spent), ("red", m.red_spent)):
                if len(heroes) != expected:
                    raise ValueError("前局选用数与全局 BP 进度不符。")
                spent = set()
                for hero in heroes:
                    if hero in spent:
                        raise ValueError("全局 BP 存在重复选用。")
                    spent.update(blocked_by_pick(hero))
                if any(a.kind == "pick" and a.side == side and a.hero_id in spent for a in self.context.history):
                    raise ValueError("本队前局已选用该英雄。")
        return self

    @property
    def needs_forecast(self) -> bool:
        return self.win_estimate and any(action.kind == "pick" for action in self.context.history)


Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
Percent = Annotated[int, Field(ge=0, le=100)]


class Recommendation(WireModel):
    hero_id: HeroId
    reason: Reason


class ModelAnalysis(WireModel):
    recommendations: list[Recommendation] = Field(max_length=5)


class WinEstimate(WireModel):
    blue: Percent
    red: Percent
    reason: Reason


class BPAnalysis(WireModel):
    recommendations: list[Recommendation]
    win_estimate: WinEstimate | None


INSTRUCTIONS = (
    "你是王者荣耀职业 BP 助手。context 是本局已确认的局面，用简洁中文作答。\n"
    f"{DRAFT_GUIDANCE}\n"
    "按优先级给出 3 至 5 个不同的合法英雄 ID，不足 3 名则全部给出。"
    "各项是本手的独立备选，不能互当队友。每项用一句话说明补位、配合或反制的具体收益或风险。"
    "不要估计或输出胜率。"
)


def _forecast(request: AnalysisRequest) -> WinEstimate:
    try:
        from analytics.models.live import model_for

        model = model_for(datetime.now(ZoneInfo("Asia/Shanghai")).date())
        m = request.matchup
        probability, reason = model.predict(
            tuple(a.hero_id for a in request.context.history),
            (m.blue_team_id, m.red_team_id), (m.blue_spent, m.red_spent),
        )
        blue = round(probability * 100)
        return WinEstimate(blue=blue, red=100 - blue, reason=reason)
    except ImportError as error:
        raise CoachError(503, "缺少胜率模型依赖，请在项目根目录运行 uv sync --locked --group analytics。") from error
    except Exception as error:
        logging.getLogger(__name__).exception("本地胜率预测失败")
        raise CoachError(503, "本地胜率模型暂不可用，请检查赛事数据后重试。") from error


async def analyze(request: AnalysisRequest, connection: ModelConnection | None, *,
                  include_choice: bool | None = None, usage: dict | None = None) -> BPAnalysis:
    position = request.context
    candidates = {hero.id for hero in position.legal_heroes}
    recommend = request.recommendations and bool(candidates)
    win = await asyncio.to_thread(_forecast, request) if request.needs_forecast else None
    if not recommend:
        return BPAnalysis(recommendations=[], winEstimate=win)
    if connection is None:
        raise CoachError(409, "请先配置本手推荐的模型连接。")

    await prepare_model()
    from langchain_core.messages import HumanMessage, SystemMessage
    from openai import APIError, APITimeoutError

    position = await with_match_lanes(position)
    snapshot = await model_snapshot(position, include_candidates=True, include_choice=include_choice)
    payload = {"context": snapshot, "recommendations": True}
    instructions = INSTRUCTIONS
    if "bpEvidence" in snapshot:
        instructions += "\n" + RELATION_GUIDANCE
    if "choiceEvidence" in snapshot:
        instructions += "\n" + CHOICE_GUIDANCE
    if usage is not None:
        usage["choice"] = "choiceEvidence" in snapshot
        usage["relations"] = "bpEvidence" in snapshot and "error" not in snapshot["bpEvidence"]
    try:
        async with model_session(connection, max_tokens=1200) as model:
            structured = model.with_structured_output(
                ModelAnalysis, method="json_schema", strict=True, include_raw=True,
            )
            response = await structured.ainvoke([
                SystemMessage(content=instructions),
                HumanMessage(content=json.dumps(payload, ensure_ascii=False)),
            ])
        if usage is not None:
            usage["tokens"] = (response["raw"].usage_metadata or {}).get("total_tokens")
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
    count = len(candidates)
    if (not min(3, count) <= len(choices) <= min(5, count) or len(set(choices)) != len(choices)
            or not candidates.issuperset(choices)):
        raise CoachError(502, "推荐名单与本手合法英雄不一致，请重试。")
    ranked = result.recommendations
    if isinstance(position, Context) and position.lane_sample is not None:
        # 稳定分组，保留模型在每组内的战术排序，不能用出场数代替强度。
        observed = {h.id for h in position.legal_heroes if h.lanes}
        ranked = sorted(ranked, key=lambda r: r.hero_id not in observed)
        label = "本届未出场" if position.lane_sample["games"] else "缺少比赛数据"
        for item in ranked:
            if item.hero_id not in observed:
                item.reason = f"备选 · {label}，分路待确认。{item.reason}"[:240]
    return BPAnalysis(recommendations=ranked, winEstimate=win)
