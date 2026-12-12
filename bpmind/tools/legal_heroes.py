"""只读查询当前手的英雄候选，并用本次工具输出核对引用。"""

from typing import Any

from langchain.tools import ToolRuntime, tool

from ..contracts import CandidateEvidence, ChatAnswer, Context, EvidenceHero, Lane, StrictModel

TOOL_NAME = "list_legal_heroes"


class Lookup(StrictModel):
    lane: Lane | None


class Citation(StrictModel):
    callId: str
    exampleHeroId: str | None


def lookup(context: Context, args: Lookup, call_id: str) -> CandidateEvidence:
    heroes = [
        EvidenceHero(id=hero.id, name=hero.name, lanes=hero.lanes)
        for hero in context.legal_heroes if args.lane is None or args.lane in hero.lanes
    ]
    return CandidateEvidence(
        callId=call_id, lane=args.lane, heroes=heroes,
        unknownLaneCount=sum(not h.lanes for h in context.legal_heroes),
    )


@tool(TOOL_NAME, response_format="content_and_artifact")
def list_legal_heroes(lane: Lane | None, runtime: ToolRuntime[Any]) -> tuple[str, CandidateEvidence]:
    """列出本手合法候选。lane 填图鉴分路，查询全部英雄时填 null。"""
    evidence = lookup(runtime.context.position, Lookup(lane=lane), runtime.tool_call_id)
    return evidence.model_dump_json(), evidence


def verified_answer(context: Context, evidence: CandidateEvidence, citation: Citation) -> ChatAnswer:
    ids = {hero.id for hero in evidence.heroes}
    valid_example = citation.exampleHeroId in ids if ids else citation.exampleHeroId is None
    if citation.callId != evidence.callId or not valid_example:
        raise ValueError("模型引用的英雄或依据与本次工具结果不符。")
    side = "蓝方" if context.side == "blue" else "红方"
    action = "可禁用" if context.kind == "ban" else "可选择"
    lane = evidence.lane or ""
    names = "、".join(h.name for h in evidence.heroes)
    reply = f"{side} {context.team} 队本手{action}的{lane}英雄共 {len(ids)} 名。"
    if names:
        reply += names + "。"
    if evidence.lane and evidence.unknownLaneCount:
        reply += f"另有 {evidence.unknownLaneCount} 名合法候选缺少图鉴分路，未列入此分路。"
    return ChatAnswer(reply=reply, evidence=evidence)
