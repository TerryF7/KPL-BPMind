"""按已确认的局面生成候选和阵容估计，服务端核对输出。"""

import asyncio
import json
import logging
from datetime import datetime
from typing import Annotated, Self
from zoneinfo import ZoneInfo

from pydantic import Field, StringConstraints, model_validator

from kpl_core.rules import blocked_by_pick
from ..draft.decision import Plan, decision
from ..draft.lanes import double_pick
from ..model.round import RoundChoice, round_model, selected_plan, tactical_reason
from ..history.lanes import with_match_lanes
from ..model.connection import CoachError, ModelConnection, model_session, prepare_model
from ..model.prompts import DETAIL_INSTRUCTIONS, INSTRUCTIONS, decision_instructions, model_snapshot
from ..schemas import Context, FinishedPosition, HeroId, WireModel
from .telemetry import model_request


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
    reason: str


class ModelRecommendation(Recommendation):
    # 只限制模型的短句。核验后附加的本地数据可能超过模型字段的长度上限。
    reason: Reason


class ModelAnalysis(WireModel):
    recommendations: list[ModelRecommendation] = Field(max_length=5)


class WinEstimate(WireModel):
    blue: Percent
    red: Percent
    reason: Reason


class BPAnalysis(WireModel):
    recommendations: list[Recommendation]
    win_estimate: WinEstimate | None
    decision: Plan | None = None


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
    position = await with_match_lanes(position)
    plan = await asyncio.to_thread(decision, position, include_choice)
    if not plan.shortlist:
        return BPAnalysis(recommendations=[], winEstimate=win, decision=plan)
    if connection is None:
        raise CoachError(409, "请先配置本手推荐的模型连接。")

    await prepare_model()
    from langchain_core.exceptions import ModelRefusalError
    from langchain_core.messages import HumanMessage, SystemMessage
    from openai import APIError, APITimeoutError

    from ..agent.replies import ReplyError, validate_response

    snapshot = await model_snapshot(position, plan=plan, include_choice=include_choice)
    payload = {"context": snapshot, "recommendations": True}
    pair = double_pick(position)
    instructions = decision_instructions(DETAIL_INSTRUCTIONS if pair else INSTRUCTIONS, position, snapshot)
    if usage is not None:
        usage["choice"] = "choiceEvidence" in snapshot
        usage["relations"] = "bpEvidence" in snapshot and "error" not in snapshot["bpEvidence"]
    try:
        async with model_session(connection, max_tokens=2000 if pair else 1200) as model:
            structured = round_model(model) if pair else model.with_structured_output(
                ModelAnalysis, method="json_schema", strict=True, include_raw=True,
            )
            messages = [
                SystemMessage(content=instructions),
                HumanMessage(content=json.dumps(payload, ensure_ascii=False)),
            ]
            response = await model_request(lambda: structured.ainvoke(messages))
        raw = response if pair else response["raw"]
        if usage is not None:
            usage["tokens"] = (getattr(raw, "usage_metadata", None) or {}).get("total_tokens")
        validate_response(raw)
        if pair:
            result = RoundChoice.model_validate_json(raw.text)
            selected = selected_plan(plan, result)
            explanation = selected.options[0].explanation()
            rows = [Recommendation(heroId=h, reason=f"{lane} · {explanation}")
                    for h, lane in zip(result.hero_ids, result.lanes)]
            return BPAnalysis(recommendations=rows, winEstimate=win, decision=selected)
        result = response["parsed"]
        if not isinstance(result, ModelAnalysis):
            raise CoachError(502, "模型返回的分析格式无效，请重试。")
    except APITimeoutError as error:
        raise CoachError(504, "模型分析超时，请稍后重试。") from error
    except APIError as error:
        raise CoachError(502, "模型分析失败，请检查模型是否支持结构化输出及账户额度。") from error
    except (ReplyError, ModelRefusalError) as error:
        raise CoachError(502, "模型未完成本手分析，请重试或切换模型。") from error
    except ValueError as error:
        raise CoachError(502, "模型返回的分析格式无效，请重试。") from error

    choices = [entry.hero_id for entry in result.recommendations]
    if len(choices) != len(plan.shortlist) or set(choices) != set(plan.shortlist):
        raise CoachError(502, "推荐名单与本手分路方案不一致，请重试。")
    indexed = {item.hero_id: item.reason for item in result.recommendations}
    options = {option.hero_ids[0]: option for option in plan.options}
    rows = [Recommendation(heroId=h, reason=options[h].explanation(tactical_reason(options[h], indexed[h])))
            for h in plan.shortlist]
    return BPAnalysis(recommendations=rows, winEstimate=win, decision=plan)
