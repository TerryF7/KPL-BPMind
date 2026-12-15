"""只读查询当前手的英雄候选，并用本次工具输出核对引用。"""

from ..schemas import CandidateEvidence, ChatAnswer, Context, EvidenceHero, Lane, StrictModel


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


def verified_answer(context: Context, evidence: CandidateEvidence, citation: Citation) -> ChatAnswer:
    ids = {hero.id for hero in evidence.heroes}
    valid_example = citation.exampleHeroId in ids if ids else citation.exampleHeroId is None
    if citation.callId != evidence.callId or not valid_example:
        raise ValueError("模型引用的英雄或依据与本次工具结果不符。")
    side = "蓝方" if context.side == "blue" else "红方"
    action = "可禁用" if context.kind == "ban" else "可选择"
    lane = evidence.lane or ""
    if context.lane_sample is not None:
        seen = [h.name for h in evidence.heroes if h.lanes]
        unseen = [h.name for h in context.legal_heroes if not h.lanes]
        lines = [context.lane_source]
        if lane and not context.lane_sample["games"]:
            lines.append(f"无法核对{lane}人选。")
        elif lane:
            lines.append(f"{side} {context.team} 队本手{action}且参考期内打过{lane}的英雄共 {len(seen)} 名。")
        else:
            lines.append(f"{side} {context.team} 队本手{action}的英雄共 {len(ids)} 名。")
        if seen:
            lines.append(f"【参考期内有出场记录 · {len(seen)} 名】\n" + "、".join(seen))
        if unseen:
            label = "参考期内未出场" if context.lane_sample["games"] else "缺少比赛数据"
            lines.append(f"【合法但{label} · {len(unseen)} 名】\n" + "、".join(unseen))
            if lane:
                lines.append(f"这组英雄的比赛分路待确认，未计入{lane}人数。")
        return ChatAnswer(reply="\n".join(lines), evidence=evidence)
    names = "、".join(h.name for h in evidence.heroes)
    reply = f"{side} {context.team} 队本手{action}的{lane}英雄共 {len(ids)} 名。"
    if names:
        reply += names + "。"
    if evidence.lane and evidence.unknownLaneCount:
        reply += f"另有 {evidence.unknownLaneCount} 名合法候选没有分路样本，未列入此分路。"
    return ChatAnswer(reply=reply, evidence=evidence)
