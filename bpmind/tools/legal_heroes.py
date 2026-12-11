"""只读查询当前手的英雄候选，并用本次工具输出核对引用。"""

import re
from typing import TYPE_CHECKING, Any, Literal, get_args

from langchain.tools import ToolRuntime, tool
from pydantic import BaseModel, ConfigDict

if TYPE_CHECKING:
    from ..coach import Context

Lane = Literal["对抗路", "中路", "打野", "发育路", "游走"]
TOOL_NAME = "list_legal_heroes"
_LIST_WORD = re.compile(
    r"本手|这(?:一)?手|当前|现在|轮到|蓝方|红方|[AB]队|第\d+[手局]|请|列出|所有|全部|"
    r"还有|目前|有|可(?:以)?|能|用|操作|挑选|选择|选人|禁用|选|禁|合法|候选|"
    r"哪些|谁|英雄|名单|清单|的|还|对抗路|中路|打野|发育路|游走|[\s，,？?。]"
)


class ToolModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Lookup(ToolModel):
    lane: Lane | None


class EvidenceHero(ToolModel):
    id: str
    name: str
    lanes: list[str]


class CandidateEvidence(ToolModel):
    callId: str
    lane: Lane | None
    heroes: list[EvidenceHero]
    unknownLaneCount: int


class Citation(ToolModel):
    callId: str
    exampleHeroId: str | None


class ChatAnswer(ToolModel):
    reply: str
    evidence: CandidateEvidence | None = None


def explicit_lanes(question: str) -> list[str]:
    return [lane for lane in get_args(Lane) if lane in question]


def question_focus(question: str) -> str:
    # A coach can describe the opponent first and then explicitly ask about this turn.
    clause = re.split(r"[，,。；;！!]", question.rstrip("。；;！! "))[-1].strip()
    return clause if re.search(r"本手|这(?:一)?手|当前", clause) else question


def lookup_policy(context: "Context", question: str) -> Literal["auto", "required", "none"]:
    """常见的本手清单句式强制查表，开放式问答由模型理解。"""
    text = question_focus(question)
    if re.search(r"(?:上|下)(?:一)?(?:手|局|轮)|历史|比分|对(?:方|面|手)|胜率|推荐|建议", text):
        return "none"
    if re.search(r"坦克|战士|刺客|法师|射手|辅助", text):
        # A role filter is distinct from a lane lookup, and the tool only supports lanes.
        return "none"
    for number, unit in re.findall(r"第\s*(\d+)\s*(局|手)", text):
        if int(number) != (context.game if unit == "局" else context.turn):
            return "none"
    other_side = "红方" if context.side == "blue" else "蓝方"
    other_team = "B" if context.team == "A" else "A"
    if other_side in text or re.search(rf"{other_team}\s*队", text, re.I):
        return "none"
    wrong_action = r"禁用|(?:可(?:以)?|能)禁|禁谁|\bban\b" if context.kind == "pick" else r"选人|(?:可(?:以)?|能)选|选谁|\bpick\b"
    if re.search(wrong_action, text, re.I) or len(explicit_lanes(text)) > 1:
        return "none"
    # Only force exhaustive lookup for the supported, affirmative candidate-list question.
    # Additional qualifiers (e.g. tactics or roles) require ordinary language interpretation.
    if (re.search(r"哪些|谁|列出|清单|名单", text) and re.search(r"可|能|合法|候选|列出", text)
            and not _LIST_WORD.sub("", text)):
        return "required"
    return "auto"


def lookup(context: "Context", args: Lookup, call_id: str) -> CandidateEvidence:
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


def verified_answer(context: "Context", evidence: CandidateEvidence, citation: Citation) -> ChatAnswer:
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
