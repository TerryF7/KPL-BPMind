"""一次结构化回答只能引用一个已经通过分路校验的完整方案。"""

import re
from typing import Annotated

from pydantic import Field, StringConstraints

from ..draft.decision import Option, Plan
from ..schemas import HeroId, Lane, WireModel

Explanation = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)]
# 统计和依据由程序生成。允许“一技能”“2 级”等战术描述。
TREND_CLAIM = re.compile(r"版本|近期|最近(?:常|流行|强势|出场)|主流|热门|强势英雄|常用阵容|非选必禁")
_UNVERIFIED = re.compile(
    TREND_CLAIM.pattern + r"|[\n\r%％]|百分之|胜率|事实依据|数据支撑|\d\s*(?:局|场|胜|负|次|成)"
    r"|[一二三四五六七八九十百千万两]+(?:成|局|场|胜|负|分之)"
)


class RoundChoice(WireModel):
    hero_ids: list[HeroId] = Field(min_length=1, max_length=2)
    lanes: list[Lane] = Field(min_length=1, max_length=2)
    reason: Explanation
    risk: Explanation
    response: Explanation


def tactical_reason(option: Option, reason: str) -> str:
    if _UNVERIFIED.search(reason):
        return option.reason
    return "战术推断 · " + reason + option._assumption


def selected_plan(plan: Plan, choice: RoundChoice) -> Plan:
    option = next((o for o in plan.options
                   if o.hero_ids == choice.hero_ids and o.lanes == choice.lanes), None)
    if option is None:
        raise ValueError("英雄或分路不属于同一个可行方案")
    selected = option.model_copy(update={
        "reason": tactical_reason(option, choice.reason),
        "risk": option.risk if _UNVERIFIED.search(choice.risk) else choice.risk,
        "response": option.response if _UNVERIFIED.search(choice.response) else choice.response,
    })
    return plan.model_copy(update={
        "shortlist": option.hero_ids, "options": [selected, *(o for o in plan.options if o != option)],
        "contested_ids": [h for h in option.hero_ids if h in plan.contested_ids],
    })


def round_model(model):
    # 让 SDK 保留原始完成状态，截断或空正文必须先判断状态，再解析 JSON。
    return model.bind(response_format={
        "type": "json_schema",
        "json_schema": {"name": "RoundChoice", "strict": True, "schema": RoundChoice.model_json_schema()},
    })
