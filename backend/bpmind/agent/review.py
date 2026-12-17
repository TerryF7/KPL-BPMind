"""一次工具查询后由模型挑选依据，数值和范围由后端原样呈现。"""

import asyncio
from time import perf_counter
from typing import Annotated, Any, Literal

from langchain.tools import ToolRuntime, tool
from pydantic import Field

from ..history import reports
from ..history.tournament import LookupProblem, query
from ..model.prompts import REVIEW_PROMPT, SELECT_PROMPT
from ..schemas import AnalyticsEvidence, ChatAnswer, Name, StrictModel
from ..services.research import requested_metrics
from ..services.telemetry import elapsed, record, report_wait

Round = Annotated[int, Field(ge=1, le=17)]
Relation = Literal["own", "enemy"]

class Selection(StrictModel):
    callId: str
    indices: list[int] = Field(max_length=8)


class EventQuery(StrictModel):
    pass


class HeroQuery(StrictModel):
    hero: Name | None
    turn: Round | None


class PairQuery(StrictModel):
    trigger: Name
    candidate: Name | None
    context: Relation
    turn: Round | None


class TeamQuery(StrictModel):
    team: Name


class PlayerQuery(StrictModel):
    player: Name
    team: Name | None
    hero: Name | None


async def _prepare(job: reports.Request):
    step = "report_interval" if job.draws else "report_fit"
    start = perf_counter()
    record(step, "running", kind="context")
    try:
        with report_wait():
            async with asyncio.timeout(reports.WAIT_SECONDS):
                await asyncio.get_running_loop().run_in_executor(reports.WORKER, job.prepare)
    except asyncio.CancelledError:
        record(step, "cancelled", kind="context", ms=elapsed(start))
        raise
    except TimeoutError as exc:
        record(step, "timeout", kind="context", ms=elapsed(start), reason="deadline")
        raise LookupProblem("本届统计等待超时，稍后重新提问可复用已完成的结果。") from exc
    except Exception as exc:
        record(step, "failed", kind="context", ms=elapsed(start), reason="storage")
        raise LookupProblem("本届统计生成失败，请检查本地数据、分析依赖和磁盘空间后重试。") from exc
    record(step, "ok", kind="context", ms=elapsed(start))


async def _review(runtime, topic, **args):
    turn = runtime.context
    ref = turn.position.bp_reference
    if turn.policy.history != "analytics" or (ref and not ref.live):
        raise ValueError("当前参考范围不能访问整届报告。")
    if previous := turn.policy.repeat:
        if previous.topic != topic:
            raise ValueError("追问的复盘类型不符。")
        args = previous.model_dump(exclude={"leagueId", "topic"})
    if turn.policy.relative:
        args.update(relative=turn.policy.relative, anchor=turn.policy.anchor)
    try:
        draws = turn.policy.report_draws
        if draws and (topic == "event" or (topic == "hero" and not args.get("hero"))):
            raise LookupProblem("请指定英雄、英雄组合、战队或选手。重抽区间只用于校正系数。")
        if draws is None and (args.get("turn") is not None or (topic == "relations" and not args.get("candidate"))):
            draws = 0
        if draws is not None:
            args.update(draws=draws, defer=True)
        try:
            evidence = await asyncio.to_thread(query, runtime.tool_call_id, turn.policy.league, topic, **args)
        except reports.BuildNeeded as pending:
            # 沿用已经校验的工具参数与调用编号，不再要求模型规划，也不重新解析相对届次。
            await _prepare(pending.request)
            args.pop("relative", None)
            args.pop("anchor", None)
            try:
                evidence = await asyncio.to_thread(query, runtime.tool_call_id, pending.request.league, topic, **args)
            except reports.BuildNeeded as exc:
                raise LookupProblem("本届统计已变化，未能核对生成结果，请重试。") from exc
    except LookupProblem as exc:
        return str(exc), exc
    return evidence.model_dump_json(exclude_none=True), evidence


@tool(response_format="content_and_artifact")
async def get_event_stats(runtime: ToolRuntime[Any]):
    """查询赛事概况、场局数、蓝红胜率和巅峰对决局数。"""
    return await _review(runtime, "event")


@tool(response_format="content_and_artifact")
async def get_hero_stats(hero: str | None, turn: int | None, runtime: ToolRuntime[Any]):
    """英雄 BP 率、胜率、一抢、分路、校正关联与重抽区间及指定 BP 轮次。hero 为空查询 BP 热度前十。"""
    return await _review(runtime, "hero", hero=hero, turn=turn)


@tool(response_format="content_and_artifact")
async def get_hero_relations(trigger: str, candidate: str | None, context: Relation, turn: int | None,
                             runtime: ToolRuntime[Any]):
    """trigger 为先亮英雄，candidate 为后续候选（不限填 null）。own 查同队搭配，enemy 查对方应对、交手与克制。"""
    return await _review(runtime, "relations", trigger=trigger, candidate=candidate, context=context, turn=turn)


@tool(response_format="content_and_artifact")
async def get_team_stats(team: str, runtime: ToolRuntime[Any]):
    """查询一支 KPL 战队的战绩、阵容、赛段表现、对手校正 BT 实力及重抽区间。"""
    return await _review(runtime, "team", team=team)


@tool(response_format="content_and_artifact")
async def get_player_stats(player: str, team: str | None, hero: str | None, runtime: ToolRuntime[Any]):
    """查询选手英雄池、分路、使用、胜负与换人校正差异及区间。未指定战队或英雄时对应字段填 null。"""
    return await _review(runtime, "player", player=player, team=team, hero=hero)


REVIEW_TOOLS = {
    "event": (get_event_stats, EventQuery),
    "hero": (get_hero_stats, HeroQuery),
    "pairs": (get_hero_relations, PairQuery),
    "team": (get_team_stats, TeamQuery),
    "player": (get_player_stats, PlayerQuery),
}


def review_answer(message, selection, question=""):
    evidence = message.artifact
    if message.status != "success":
        raise ValueError("查询失败。")
    if isinstance(evidence, LookupProblem):
        record("citation", "clarify", kind="answer", call_id=message.tool_call_id, reason="lookup")
        return ChatAnswer(reply=str(evidence))
    if (not isinstance(evidence, AnalyticsEvidence) or not isinstance(selection, Selection)
            or selection.callId != message.tool_call_id or evidence.callId != selection.callId
            or any(not 0 <= i < len(evidence.facts) for i in selection.indices)):
        raise ValueError("赛事依据与本次查询不符。")
    indices = set(selection.indices)
    # 单名英雄的明确问题仅展示请求的指标。模型漏选或选错行时从本次证据中补齐。
    missing = []
    if evidence.scope and evidence.scope.topic == "hero" and evidence.scope.hero:
        metrics = requested_metrics(question)
        if metrics and not any(word in question for word in ("校正", "赛段", "区间", "轮次", "分路", "出场率", "禁用率")):
            indices.clear()
            for metric in metrics:
                matches = [i for i, fact in enumerate(evidence.facts) if metric in fact.label]
                if len(matches) == 1:
                    indices.update(matches)
                else:
                    missing.append(metric)
            if indices != set(selection.indices):
                record("verify_facts", "ok", kind="answer", call_id=selection.callId, refs=sorted(indices))
    # 条件选择与对照成对展示，避免模型只挑选较高的那一侧。
    for i, fact in enumerate(evidence.facts[:-1]):
        if fact.label.startswith(("己方已选", "对方已选")) and indices.intersection((i, i + 1)):
            indices.update((i, i + 1))
    rows = [evidence.facts[i] for i in sorted(indices)]
    record("citation", "ok" if rows else "partial", kind="answer", call_id=selection.callId,
           refs=sorted(indices), reason=None if rows else "missing_data")
    lines = [f"【赛事复盘 · {evidence.league}】"]
    lines.extend(f"{f.label}  {f.value}" for f in rows)
    if missing:
        record("verify_facts", "partial", kind="answer", reason="missing_data")
        lines.append("缺少可核对的指标：" + "、".join(missing) + "。")
    elif not rows:
        lines.append("本次查询没有可直接回答该问题的证据。")
    lines.extend(evidence.notes[1:])
    return ChatAnswer(reply="\n".join(lines), analyticsEvidence=evidence)
