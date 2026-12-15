"""根据已确认的 Pick 和分路样本核对空位，保持规则引擎的合法池不变。"""

from collections.abc import Iterator
from itertools import combinations, permutations, product
from math import prod, sqrt
from typing import get_args

from kpl_core.rules import TURNS, blocked_by_pick

from ..schemas import Action, Context, Hero, Lane, Side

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
        return "分路冲突"
    return "五路齐全" if gaps == {()} else sorted(gaps)


def side_gaps(position: Context, side: Side) -> Gaps | str:
    return lane_gaps([a for a in position.history if a.side == side and a.kind == "pick"])


def double_pick(position: Context) -> bool:
    # 只推演本队可以立即连选的两手。中间隔了对方操作就不能沿用当前池。
    current = (1 if position.side == "blue" else 2, "pick")
    return position.kind == "pick" and TURNS[position.turn - 1:position.turn + 1] == (current, current)


def lane_support(position: Context, hero_id: str, lane: str) -> float:
    counts = (position.lane_sample or {}).get("counts", {}).get(hero_id)
    return sqrt(counts[lane] / max(counts.values())) if counts else 1.0


def _open_support(position: Context, gaps: Gaps, size: int):
    # 同样可行时，优先保留已选英雄的主分路。最多只枚举五个位置的排列。
    own = position.kind == "pick"
    picks = [a for a in position.history if a.kind == "pick" and (a.side == position.side) == own]
    weights = {}
    for gap in gaps:
        filled = [lane for lane in LANES if lane not in gap]
        best = max(prod(lane_support(position, a.hero_id, lane) for a, lane in zip(picks, lanes))
                   for lanes in permutations(filled)
                   if all(lane in a.lanes for a, lane in zip(picks, lanes)))
        for lanes in permutations(gap, size):
            weights[lanes] = max(best, weights.get(lanes, 0))
    return weights


def fitted_options(position: Context, gaps: Gaps, *, anchor: Hero | None = None):
    """选择看己方，禁用看对方。每组只返回同一可行分配中支持度最高的排法。"""
    pair = double_pick(position)
    size = 2 if pair else 1
    allowed = _open_support(position, gaps, size)
    heroes = [h for h in position.legal_heroes if h.lanes]
    groups = combinations(heroes, size) if anchor is None or not pair else (
        (anchor, hero) for hero in heroes if hero.id != anchor.id
    )
    for group in groups:
        if pair and group[1].id in blocked_by_pick(group[0].id):
            continue
        best = None
        # 支持度相同时优先按搭档的分路顺序，与首人锁定后的单选保持一致。
        for reverse in product(*(h.lanes for h in reversed(group))):
            lanes = reverse[::-1]
            if lanes not in allowed:
                continue
            fit = allowed[lanes] * prod(lane_support(position, h.id, lane) for h, lane in zip(group, lanes))
            if best is None or fit > best[1]:
                best = tuple(zip(group, lanes)), fit
        if best:
            yield best


def fitting_choices(position: Context, gaps: Gaps, *, anchor: Hero | None = None) -> Iterator[Assignment]:
    if position.kind == "pick":
        for choice, _ in fitted_options(position, gaps, anchor=anchor):
            yield choice
