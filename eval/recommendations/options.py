"""在同一可见英雄池内枚举补位、蓝方双选和红方末选余量。"""

from dataclasses import dataclass
from itertools import combinations

from kpl_core.rules import blocked_by_pick

from eval.bp.structure import assign


def visible_lanes(context, side):
    picks = [a for a in context.history if a.kind == "pick" and a.side == side]
    ids = tuple(x.hero_id for x in picks)
    counts = {a.hero_id: dict.fromkeys(a.lanes or (), 1) for a in picks}
    counts.update({hero.id: dict.fromkeys(hero.lanes, 1) for hero in context.legal_heroes})
    return ids, counts


def finishers(context):
    """空集表示池内无解。None 表示无法判断或在本手之前已经冲突。"""
    visible, counts = visible_lanes(context, context.side)
    if context.kind != "pick" or len(visible) != 4:
        raise ValueError("要求已有四名己方英雄的选择局面")
    if assign(visible, counts).status != "covered":
        return None
    return frozenset(hero.id for hero in context.legal_heroes
                     if assign((*visible, hero.id), counts).status == "covered")


def pairs(context, side):
    visible, counts = visible_lanes(context, side)
    if len(visible) != 3:
        raise ValueError("需要三名已选英雄")
    if assign(visible, counts).status != "covered":
        return None
    result = {h.id: set() for h in context.legal_heroes}
    for a, b in combinations(result, 2):
        if b in blocked_by_pick(a):
            continue
        if assign((*visible, a, b), counts).status == "covered":
            result[a].add(b)
            result[b].add(a)
    return result


def preferred(pool):
    return min(pool, key=lambda h: (-pool[h], int(h)))


def after(pool, first):
    blocked = blocked_by_pick(first)
    return {h: n for h, n in pool.items() if h not in blocked}


@dataclass(frozen=True)
class Reserve:
    before: int
    replies: int
    worst: int


def responses(red, blue):
    """先手取走一种形态会同时阻断蓝方其他形态，双选的封锁也按形态并集扣除。"""
    removed = [blocked_by_pick(a) | blocked_by_pick(b) for a, others in blue.items()
               for b in sorted(others) if a < b]
    result = {}
    for h, last in red.items():
        if not last:
            continue
        replies = [len(last - mask) for mask in removed if h not in mask]
        if not replies:
            return {}
        result[h] = Reserve(len(last), len(replies), min(replies))
    return result


@dataclass(frozen=True)
class Options:
    keep: frozenset
    deny: frozenset


def edges(graph):
    return frozenset((a, b) for a, neighbors in graph.items() for b in neighbors if a < b)


def graphs(case):
    ctx = case.context
    if ctx.turn not in (16, 17):
        raise ValueError("只支持末禁和红方第四次选人")
    blue = ctx.model_copy(update={"legal_heroes": list(case.opposing_pool)})
    return pairs(ctx, "red"), pairs(blue, "blue")


def alternatives(red, blue, turn):
    """末禁只移除一个形态，选用则占据全部形态。组合按无序对计。"""
    if red is None or blue is None or not any(red.values()) or not any(blue.values()):
        return {}
    mine, theirs = edges(blue), edges(red)
    result = {}
    for hero, partners in red.items():
        if turn == 16:
            keep = frozenset(pair for pair in mine if hero not in pair)
            deny = frozenset(pair for pair in theirs if hero in pair)
        elif turn == 17:
            if not partners:
                continue
            keep = frozenset(partners)
            mask = blocked_by_pick(hero)
            deny = frozenset(pair for pair in mine if not mask.isdisjoint(pair))
        else:
            raise ValueError("不支持的手次")
        result[hero] = Options(keep, deny)
    return result
