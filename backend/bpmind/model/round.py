"""一次结构化回答只能引用一个已经通过分路校验的完整方案。"""

from typing import Annotated

from pydantic import Field, StringConstraints

from ..draft.decision import Plan
from ..schemas import HeroId, Lane, WireModel

Explanation = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)]


class RoundChoice(WireModel):
    hero_ids: list[HeroId] = Field(min_length=1, max_length=2)
    lanes: list[Lane] = Field(min_length=1, max_length=2)
    reason: Explanation
    risk: Explanation
    response: Explanation


def selected_plan(plan: Plan, choice: RoundChoice) -> Plan:
    option = next((o for o in plan.options
                   if o.hero_ids == choice.hero_ids and o.lanes == choice.lanes), None)
    if option is None:
        raise ValueError("英雄或分路不属于同一个可行方案")
    selected = option.model_copy(update={"reason": choice.reason + "\n" + option.reason,
                                         "risk": choice.risk, "response": choice.response})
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
