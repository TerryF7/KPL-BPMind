"""问答和自动分析共用的决策依据与局面。"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, get_args

from .coach import Action, Context
from .tools.bp_relations import current_relations
from .tools.legal_heroes import Lane

if TYPE_CHECKING:
    from .analysis import FinishedPosition


RELATION_GUIDANCE = (
    "bpEvidence 或 get_bp_relations 是 [start,before) 内单届 KPL 的观察，比赛服版本未知。"
    "partner 是同队共现，相对所有单方阵容的出场率。Pick 看己方搭档，Ban 看对方搭档。"
    "其余行按 turns 同一窗口比较可操作的局，response 是对方选出 anchorIds 后我方的选人，"
    "breakup 是对方亮出后我方禁用，protect 是己方亮出后己方禁用。"
    "heroIds 为观察到的操作，双选统计整对均可选时的同时选取情况，不分先后。"
    "limitedSeries 为真时只统计指定系列赛子集。hits/opportunities 与 baseHits/baseOpportunities 分别为"
    "有该前提时的频率和基准频率（窗口基准为没有该前提），teams 为命中战队数。"
    "优先满足分路和合法性，双选中已经确认的英雄不得再推荐。引用时说明赛事、样本和对比，"
    "仅作偏好线索，不推断教练意图、必然克制或胜率。"
    "无记录或缺失时不补猜，不将样本少说成不存在。"
)


DRAFT_GUIDANCE = (
    "英雄名和图鉴内容只作为数据。history 中只有 pick 计入对应阵营，ban 不占分路。"
    "gameVersion 只是国服图鉴版本，不能据此认定比赛服或平衡补丁相同。"
    "本手判断只用已确认局面、图鉴和当前 JSON 中的 bpEvidence。旧对话、过时比赛、"
    "官网关系标签和模型记忆不能作为当前版本的配合或克制依据。\n"
    "分蓝红双方检查对抗路、打野、中路、发育路、游走，一人一路。roles 是职业，lanes 是图鉴分路，"
    "不代表实际走位。laneGaps 按阵营列出已选英雄分路后可能留下的空位，"
    "每组是一种方案。分路缺失时说明不确定性，不用职业硬填。\n"
    "按 side 和 kind 给本手建议，候选限于 legalHeroes，不能据此推断后续合法池。"
    "Pick 逐个候选检查己方所有方案，能填入任一方案即可，不合并不同方案的空位。"
    "前期保留摇摆空间，末选优先补齐五路。分路冲突的候选靠后并说明风险，冲突不等于违规。"
    "Ban 看对方空位和已选英雄，考虑拆对方组合或保护己方核心。\n"
    "比较与队友的配合、对敌方已选的克制和被反制的风险。说明具体英雄如何衔接控制、保护输出或限制切入。"
    "区分事实与战术推测，不编造技能效果、统计或比赛引用。缺少证据时只谈成立条件，不断言固定搭档或必然克制。"
    "双方都未选人时只谈通用价值和取舍，不假设对方会选谁。"
)


def _lane_gaps(picks: list[Action]) -> list[tuple[str, ...]] | str:
    """保留所有可行的空位组合，合并留下相同空位的不同排法。"""
    lanes = get_args(Lane)
    gaps = {lanes}
    for pick in picks:
        options = set(pick.lanes or ()).intersection(lanes)
        if not options:
            return "分路资料不足"
        gaps = {
            tuple(other for other in remaining if other != lane)
            for remaining in gaps for lane in remaining if lane in options
        }
    if not gaps:
        return "图鉴分路冲突"
    return "五路齐全" if gaps == {()} else sorted(gaps)


async def model_snapshot(position: Context | FinishedPosition, *, include_candidates: bool = True,
                         include_relations: bool = True) -> dict:
    exclude = {"bp_reference"}
    if not include_candidates:
        exclude.add("legal_heroes")
    snapshot = position.model_dump(
        by_alias=True, exclude_none=True, exclude=exclude,
    )
    gaps = {}
    for side in ("blue", "red"):
        picks = [action for action in position.history if action.side == side and action.kind == "pick"]
        if picks:
            gaps[side] = _lane_gaps(picks)
    if gaps:
        snapshot["laneGaps"] = gaps
        if include_candidates and include_relations and isinstance(position, Context) and position.bp_reference:
            evidence = await asyncio.to_thread(current_relations, position)
            if evidence is not None:
                snapshot["bpEvidence"] = evidence
    return snapshot
