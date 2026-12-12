"""根据已确认的 Pick 和图鉴分路核对空位，保持规则引擎的合法池不变。"""

from collections.abc import Iterator
from itertools import combinations, permutations, product
from typing import get_args

from data.kpl_dataset.release.bp_history import TURNS, blocked_by_pick

from .contracts import Action, Context, Hero, Lane, Side

LANES = get_args(Lane)
Gaps = list[tuple[str, ...]]
Assignment = tuple[tuple[Hero, str], ...]


def lane_gaps(picks: list[Action]) -> Gaps | str:
    """保留所有可行的空位组合，合并留下相同空位的不同排法。"""
    gaps = {LANES}
    for pick in picks:
        options = set(pick.lanes or ()).intersection(LANES)
        if not options:
            return "分路资料不足"
        gaps = {
            tuple(other for other in remaining if other != lane)
            for remaining in gaps for lane in remaining if lane in options
        }
    if not gaps:
        return "图鉴分路冲突"
    return "五路齐全" if gaps == {()} else sorted(gaps)


def side_gaps(position: Context, side: Side) -> Gaps | str:
    return lane_gaps([a for a in position.history if a.side == side and a.kind == "pick"])


def double_pick(position: Context) -> bool:
    # 只推演本队可以立即连选的两手。中间隔了对方操作就不能沿用当前池。
    current = (1 if position.side == "blue" else 2, "pick")
    return position.kind == "pick" and TURNS[position.turn - 1:position.turn + 1] == (current, current)


def fitting_choices(position: Context, gaps: Gaps, *, anchor: Hero | None = None) -> Iterator[Assignment]:
    """每名候选或无序组合只返回一种可行分配，防止摇摆英雄重复计数。"""
    if position.kind != "pick":
        return
    if not double_pick(position):
        open_lanes = {lane for gap in gaps for lane in gap}
        for hero in position.legal_heroes:
            lane = next((lane for lane in hero.lanes if lane in open_lanes), None)
            if lane:
                yield ((hero, lane),)
        return

    # 同一组空位中必须能同时安排两人。不能跨两个摇摆方案拼出一对。
    allowed = {pair for gap in gaps for pair in permutations(gap, 2)}
    pairs = combinations(position.legal_heroes, 2) if anchor is None else (
        (anchor, hero) for hero in position.legal_heroes if hero.id != anchor.id
    )
    for first, second in pairs:
        if second.id in blocked_by_pick(first.id):
            continue
        # 先按搭档自己的图鉴顺序分组，与确认第一名后单选补位的显示一致。
        for other_lane, first_lane in product(second.lanes, first.lanes):
            if (first_lane, other_lane) in allowed:
                yield ((first, first_lane), (second, other_lane))
                break
