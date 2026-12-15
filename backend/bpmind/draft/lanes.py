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


def _gap_support(position: Context, side: Side, gaps: Gaps):
    """每组空位只计已选英雄中样本支持度最高的排法。"""
    picks = [a for a in position.history if a.kind == "pick" and a.side == side]
    for gap in gaps:
        filled = [lane for lane in LANES if lane not in gap]
        best = max(prod(lane_support(position, a.hero_id, lane) for a, lane in zip(picks, lanes))
                   for lanes in permutations(filled)
                   if all(lane in a.lanes for a, lane in zip(picks, lanes)))
        yield gap, best


def recommendation_gaps(position: Context, side: Side) -> Gaps | str:
    """先排已选英雄，再看候选。无样本的受限回放只能按题面核对可行性。"""
    gaps = side_gaps(position, side)
    if isinstance(gaps, str) or len(gaps) == 1 or position.lane_sample is None:
        return gaps
    # 年度战报按次数降序，同次数按固定分路顺序。主分路不冲突时直接锁定。
    primary = [a.lanes[0] for a in position.history if a.kind == "pick" and a.side == side]
    if len(set(primary)) == len(primary):
        return [tuple(lane for lane in LANES if lane not in primary)]
    # 只有已确认的英雄挤在同一位置时才用次分路解冲突，不为新候选挪位置。
    gap, _ = max(_gap_support(position, side, gaps), key=lambda item: item[1])
    return [gap]


def _candidate_lanes(position: Context, hero: Hero):
    return hero.lanes[:1] if position.lane_sample is not None else hero.lanes


def contested(position: Context) -> set[str]:
    """合法池已按选人方（禁用时为对方）过滤。再检查另一方全局消耗与空位。"""
    shared = position.shared_pick_ids
    if shared is None and position.game > 1 and position.global_bp:
        return set()
    other = "red" if position.side == "blue" else "blue"
    side = other if position.kind == "pick" else position.side
    gaps = recommendation_gaps(position, side)
    if isinstance(gaps, str):
        return set()
    open_lanes = {lane for gap in gaps for lane in gap}
    return {hero.id for hero in position.legal_heroes
            if (shared is None or hero.id in shared)
            and open_lanes.intersection(_candidate_lanes(position, hero))}


def fitted_options(position: Context, gaps: Gaps, *, anchor: Hero | None = None, recommend: bool = True):
    """选择看己方，禁用看对方。每组只返回同一可行分配中支持度最高的排法。"""
    pair = double_pick(position)
    size = 2 if pair else 1
    other = "red" if position.side == "blue" else "blue"
    side = position.side if position.kind == "pick" else other
    allowed = {}
    for gap, best in _gap_support(position, side, gaps):
        for lanes in permutations(gap, size):
            allowed[lanes] = max(best, allowed.get(lanes, 0))
    heroes = [h for h in position.legal_heroes if h.lanes]
    groups = combinations(heroes, size) if anchor is None or not pair else (
        (anchor, hero) for hero in heroes if hero.id != anchor.id
    )
    for group in groups:
        if pair and group[1].id in blocked_by_pick(group[0].id):
            continue
        best = None
        # 支持度相同时优先按搭档的分路顺序，与首人锁定后的单选保持一致。
        for reverse in product(*(_candidate_lanes(position, h) if recommend else h.lanes for h in reversed(group))):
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
        for choice, _ in fitted_options(position, gaps, anchor=anchor, recommend=False):
            yield choice
