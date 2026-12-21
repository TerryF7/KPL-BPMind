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


def _candidate_lanes(hero: Hero, *, primary_only: bool):
    return hero.lanes[:1] if primary_only else hero.lanes


def contested(position: Context) -> set[str]:
    """合法池已按选人方（禁用时为对方）过滤。再检查另一方全局消耗与空位。"""
    shared = set(position.shared_pick_ids) if position.shared_pick_ids is not None else None
    if shared is None and position.game > 1 and position.global_bp:
        return set()
    other = "red" if position.side == "blue" else "blue"
    side = other if position.kind == "pick" else position.side
    gaps = recommendation_gaps(position, side)
    if isinstance(gaps, str):
        return set()
    open_lanes = {lane for gap in gaps for lane in gap}
    primary_only = position.lane_sample is not None
    return {hero.id for hero in position.legal_heroes
            if (shared is None or hero.id in shared)
            and open_lanes.intersection(_candidate_lanes(hero, primary_only=primary_only))}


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
    # 同一英雄与不同搭档组合时，分路及其支持度都不变。
    open_lanes = {lane for lanes in allowed for lane in lanes}
    primary_only = recommend and position.lane_sample is not None

    def supports(hero):
        lanes = _candidate_lanes(hero, primary_only=primary_only)
        return [(lane, lane_support(position, hero.id, lane)) for lane in lanes if lane in open_lanes]

    candidates = [(h, options) for h in position.legal_heroes if (options := supports(h))]
    if not pair:
        for hero, options in candidates:
            fits = ((lane, allowed[(lane,)] * weight) for lane, weight in options)
            lane, fit = max(fits, key=lambda item: item[1])
            yield ((hero, lane),), fit
        return

    if anchor is None:
        if primary_only:
            # 年度双选同分时按英雄 ID 排序，避免前端图鉴顺序影响首组和展示。
            candidates.sort(key=lambda item: item[0].id)
        groups = combinations(candidates, 2)
        blocked = {hero.id: blocked_by_pick(hero.id) for hero, _ in candidates}
    else:
        first = (anchor, supports(anchor))
        if not first[1]:
            return
        groups = ((first, item) for item in candidates)
        blocked = {anchor.id: blocked_by_pick(anchor.id)}
    for (a, left), (b, right) in groups:
        if b.id in blocked[a.id]:
            continue
        if primary_only:
            # 年度推荐每人只有一个主分路，直接查两路能否同时补位。
            (la, wa), (lb, wb) = left[0], right[0]
            support = allowed.get((la, lb))
            if support is not None:
                yield ((a, la), (b, lb)), support * (wa * wb)
            continue
        best = None
        # 支持度相同时优先按搭档的分路顺序，与首人锁定后的单选保持一致。
        for (right_lane, right_weight), (left_lane, left_weight) in product(right, left):
            support = allowed.get((left_lane, right_lane))
            if support is None:
                continue
            fit = support * (left_weight * right_weight)
            if best is None or fit > best[1]:
                best = ((a, left_lane), (b, right_lane)), fit
        if best:
            yield best


def fitting_choices(position: Context, gaps: Gaps, *, anchor: Hero | None = None) -> Iterator[Assignment]:
    if position.kind == "pick":
        for choice, _ in fitted_options(position, gaps, anchor=anchor, recommend=False):
            yield choice
