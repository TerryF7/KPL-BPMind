"""无需模型的分路核对。只读本手快照，不访问比赛库或对话历史。"""

from collections import defaultdict
from typing import Literal, Self

from pydantic import model_validator

from kpl_core.rules import blocked_by_pick

from ..schemas import Context, Hero, HeroId, Side, WireModel
from .lanes import LANES, Assignment, Gaps, double_pick, fitting_choices, side_gaps

_SIDE = {"blue": "蓝方", "red": "红方"}


class LaneCheck(WireModel):
    context: Context
    check: Literal["lineups", "fit"]
    hero_id: HeroId | None = None

    @property
    def anchor(self) -> Hero | None:
        return next((h for h in self.context.legal_heroes if h.id == self.hero_id), None)

    @model_validator(mode="after")
    def check_hero(self) -> Self:
        if self.hero_id is not None and (
            self.check != "fit" or not double_pick(self.context) or self.anchor is None
        ):
            raise ValueError("只可在连选首手指定一名合法英雄试算。")
        return self


def _summary(side: Side, gaps: Gaps | str) -> str:
    if isinstance(gaps, str):
        return f"{_SIDE[side]}{gaps}。"
    if gaps == [LANES]:
        return f"{_SIDE[side]}尚未选人，五路均可安排。"
    return f"{_SIDE[side]}还缺" + "，或".join("、".join(gap) for gap in gaps) + "。"


def _pairs(position: Context, gaps: Gaps) -> list[str]:
    # 优先展示不同的英雄，避免一屏都是同一个首选。合计覆盖完整合法池。
    examples: list[Assignment] = []
    additional: list[Assignment] = []
    used = set()
    total = 0
    for choice in fitting_choices(position, gaps):
        total += 1
        if len(examples) >= 5:
            continue
        if any(hero.id in used for hero, _ in choice):
            if len(additional) < 5:
                additional.append(choice)
            continue
        examples.append(choice)
        used.update(hero.id for hero, _ in choice)
    if not total:
        return ["当前没有可同时填入两个空位的组合。"]
    examples.extend(additional[:5 - len(examples)])
    result = "补齐五路" if len(gaps[0]) == 2 else "填入不同空位"
    lines = [f"共 {total} 组双选可{result}。" + ("以下列出 5 组示例。" if total > 5 else "")]
    lines.extend(" + ".join(f"{hero.name}（{lane}）" for hero, lane in group) for group in examples)
    return lines


def _singles(position: Context, gaps: Gaps, anchor: Hero | None) -> list[str]:
    # 每名英雄只展示一种可行分路，确保分组合计等于不同候选数。
    groups = defaultdict(list)
    for choice in fitting_choices(position, gaps, anchor=anchor):
        hero, lane = choice[-1]
        group = f"{anchor.name}走{choice[0][1]}，搭配{lane}" if anchor else lane
        groups[group].append(hero.name)
    total = sum(map(len, groups.values()))
    if not total:
        return [f"指定{anchor.name}后，没有能一起补位的英雄。" if anchor else "本手没有能填入空位的英雄。"]
    result = "补齐五路" if len(gaps[0]) == (2 if anchor else 1) else "填入空位"
    subject = f"与{anchor.name}一起" if anchor else ""
    lines = [f"有 {total} 名英雄可{subject}{result}，每人只列一种可行分路。"]
    lines.extend(f"{label}（{len(names)} 名）　" + "、".join(names) for label, names in groups.items())
    return lines


def local_report(request: LaneCheck) -> str:
    report = _report(request)
    source = request.context.lane_source
    return f"{report}\n{source}" if source else report


def _report(request: LaneCheck) -> str:
    position = request.context
    if request.check == "lineups" or position.kind == "ban":
        intro = ["本手为禁用，不能据此推算下一手的可选英雄。"] if request.check == "fit" else []
        return "\n".join([
            *intro, _summary("blue", side_gaps(position, "blue")), _summary("red", side_gaps(position, "red")),
            "只按已选英雄的分路记录核对，禁用不占位置。",
        ])

    gaps = side_gaps(position, position.side)
    if isinstance(gaps, str):
        return f"{_SIDE[position.side]}{gaps}，无法确定还可补哪些位置。分路判断不影响禁选合法性。"
    anchor = request.anchor
    if anchor and not set(anchor.lanes).intersection(LANES):
        return f"{anchor.name}缺少分路样本，无法核对双选组合。"
    lines = [_summary(position.side, gaps)]
    if double_pick(position) and not anchor:
        lines.extend(_pairs(position, gaps))
    else:
        lines.extend(_singles(position, gaps, anchor))
    blocked = blocked_by_pick(anchor.id) if anchor else set()
    missing = [h.name for h in position.legal_heroes if h.id not in blocked and not set(h.lanes).intersection(LANES)]
    if missing:
        lines.append(f"另有 {len(missing)} 名候选缺少分路样本，未计入。")
        if position.lane_source:
            lines.append("【合法备选 · 分路待确认】\n" + "、".join(missing))
    lines.append("只核对分路，不代表强弱或实际走位。")
    return "\n".join(lines)
