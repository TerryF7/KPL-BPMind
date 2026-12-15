"""从同队同类禁选集合构造可复核的模拟题，不假定接口数组是真实手序。"""

import hashlib
import json
from dataclasses import dataclass

from bpmind.draft.lanes import double_pick
from bpmind.schemas import Action, Context, Hero
from kpl_core.rules import TURNS, blocked_by_pick

from eval.bp.structure import LANES, lane_reference, states
from eval.datasets.cohorts import Game, cohorts
from eval.datasets.records import Draft, hero_names

SIDES = ("blue", "red")


@dataclass(frozen=True)
class Scenario:
    game: Game
    league: str
    context: Context
    frequency: dict[str, int]
    opposing_pool: tuple[Hero, ...] = ()


@dataclass(frozen=True)
class Task:
    label: str
    case: Scenario


def simulated(gid: str, draft: Draft):
    """各集合用可复算的哈希独立排列。元流之子的形态先禁后选。"""
    groups = {}
    for kind, sides in (("ban", draft.bans), ("pick", draft.picks)):
        def order(hero, kind=kind):
            multi = len(blocked_by_pick(hero)) > 1
            digest = hashlib.sha256(f"simulation-1/{gid}/{hero}".encode()).digest()
            return (multi if kind == "pick" else not multi), digest

        for camp, heroes in enumerate(sides, 1):
            if len(heroes) != 5:
                raise ValueError("模拟前缀需要完整的普通局禁选集合")
            groups[camp, kind] = iter(sorted(heroes, key=order))
    actions = tuple(next(groups[turn]) for turn in TURNS)
    occupied(actions)
    return actions


def occupied(prefix):
    taken = set()
    for (_, kind), hero in zip(TURNS[:len(prefix)], prefix, strict=True):
        if hero in taken:
            raise ValueError("模拟前缀存在重复或形态冲突")
        taken.update(blocked_by_pick(hero) if kind == "pick" else {hero})
    return taken


def _context(db, game, prefix, used, catalog):
    # 只查询已展示英雄的名称。不会把目标局未展示英雄加入参考候选池。
    visible = dict(db.execute("""
        SELECT hero_id, hero_name FROM bp_actions
        WHERE game_id=? AND hero_id IN (SELECT value FROM json_each(?))
    """, (game.id, json.dumps(prefix))))
    history = []
    for (side, kind), hid in zip(TURNS[:len(prefix)], prefix, strict=True):
        history.append(Action(
            side=SIDES[side - 1], kind=kind, heroId=hid, hero=visible[hid], roles=[],
            lanes=catalog[hid].lanes if hid in catalog else [],
        ))
    side, kind = TURNS[len(prefix)]
    team = side - 1 if kind == "pick" else 2 - side
    unavailable = occupied(prefix) | used[team]
    return Context(
        history=history, turn=len(prefix) + 1, game=game.number, side=SIDES[side - 1],
        team="A" if side == 1 else "B", bestOf=5, globalBP=True,
        kind=kind, phase="第二轮选择" if kind == "pick" else "第二轮禁用",
        gameVersion="模拟局面，分路取自参考期，比赛服版本未知",
        legalHeroes=[hero for hid, hero in catalog.items() if hid not in unavailable],
    )


def scenarios(db, split, turn=20):
    if turn not in (16, 17, 18, 20):
        raise ValueError("只支持末禁及最后三个选择窗口")
    for batch in cohorts(db, split):
        counts, _ = lane_reference(db, batch)
        names = hero_names(db, [g.id for g in batch.reference])
        catalog = {
            h: Hero(id=h, name=names[h], roles=[], lanes=[lane for lane in LANES if counts[h][lane]])
            for h in sorted(counts, key=int)
        }
        for game, played, used in states(db, batch):
            prefix = simulated(game.id, played)[:turn - 1]
            context = _context(db, game, prefix, used, catalog)
            opposite = ()
            if turn in (16, 17):
                # 第 16 手禁用针对红方池，第 17 手由红方选人。补算此时蓝方自己的可选池。
                blocked = occupied(prefix) | used[0]
                opposite = tuple(h for hid, h in catalog.items() if hid not in blocked)
            yield Scenario(game, batch.league, context,
                           {h.id: counts[h.id].total() for h in context.legal_heroes}, opposite)


def valid_list(ids, pool, context=None):
    if context and double_pick(context):
        return (len(ids) == 2 and set(ids) <= set(pool) and ids[1] not in blocked_by_pick(ids[0]))
    minimum = 1 if context else min(3, len(pool))
    return (minimum <= len(ids) <= min(5, len(pool))
            and len(set(ids)) == len(ids) and set(ids) <= set(pool))
