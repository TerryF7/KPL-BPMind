"""冻结年总开赛前的自然年样本，用真实公开前缀核对本地方案。无需模型。"""

import json
from contextlib import closing
from datetime import date
from itertools import product
from math import prod

from analytics.decisions import replay
from analytics.events import events
from bpmind.draft.decision import decision
from bpmind.history.advice import season
from bpmind.schemas import Action, BPReference, Context, Hero
from kpl_core.dataset import connect
from kpl_core.lanes import current_lanes
from kpl_core.rules import WINDOWS

PHASES = {**dict.fromkeys(range(1, 5), "第一轮禁用"), 5: "蓝方一抢", **dict.fromkeys(range(11, 17), "第二轮禁用")}
SIDES = ("blue", "red")


def occupied_lanes(ctx):
    """独立复核对方已占分路。固定已选英雄后，次数乘积与归一化支持度的排序相同。"""
    picks = [a for a in ctx.history if a.side != ctx.side and a.kind == "pick"]
    counts = ctx.lane_sample["counts"]
    weights = {
        lanes: prod(counts[p.hero_id][lane] for p, lane in zip(picks, lanes))
        for lanes in product(*(p.lanes or () for p in picks)) if len(set(lanes)) == len(picks)
    }
    if not weights:
        return None
    best = max(weights.values())
    return set.intersection(*(set(lanes) for lanes, value in weights.items() if value == best))


def positions(game, best_of, team_a, ref, sample, catalog):
    """每轮先出题，再释放实际操作。双选整轮加入前缀，内部顺序无意义。"""
    history = []
    for state, selected in replay(game):
        turn = WINDOWS[state.number - 1][0]
        if turn > 16:
            break
        if not selected:
            # 当前模拟器不能表示空禁，其后前缀也不再完整。
            break
        side = SIDES[state.side]
        if turn in PHASES and selected[0] not in state.blocked:
            legal = [hero for key, hero in catalog.items() if key not in state.blocked]
            extra = {}
            if game.number > 1 and "shared_pick_ids" in Context.model_fields:
                # 允许同一份题面复算旧服务，旧协议不接受双方可抢池。
                spent = game.teams[0].spent | game.teams[1].spent
                extra["sharedPickIds"] = [h.id for h in legal if h.id not in spent]
            ctx = Context(
                game=game.number, bestOf=best_of, globalBP=best_of > 1, gameVersion="未知", bpReference=ref,
                turn=turn, phase=PHASES[turn], side=side, kind=state.kind, history=history,
                team="A" if game.teams[state.side].id == team_a else "B",
                blueTeamId=game.teams[0].id, redTeamId=game.teams[1].id,
                legalHeroes=legal, **extra,
            )
            ctx._lane_sample = sample
            yield ctx, selected[0]
        for hid in selected:
            hero = catalog.get(hid)
            history.append(Action(side=side, kind=state.kind, heroId=hid, hero=hero.name if hero else hid,
                                  lanes=hero.lanes if hero and state.kind == "pick" else None))


def evaluate():
    with closing(connect()) as db:
        finals, = events(db, "20260004")
        formats = dict(db.execute("SELECT COALESCE(match_id, match_key), bo FROM matches WHERE league_id=?",
                                  (finals.id,)))
    cutoff = date.fromisoformat(min(g.day for g in finals.games))
    ref = BPReference(decisionDate=cutoff.isoformat())
    data = season(cutoff)
    lanes = current_lanes(cutoff)
    catalog = {h: Hero(id=h, name=name, roles=[], lanes=list(lanes["counts"].get(h, {})))
               for h, name in sorted(data.names.items())}
    groups = {phase: dict(tests=0, in_pool=0, covered=0, hit5=0) for phase in PHASES.values()}
    ban_audit = dict(options=0, occupied=0, first_occupied=0, unverified=0)
    teams = {g.match: g.teams[0].id for g in finals.games if g.number == 1}
    for game in finals.drafts:
        if not game.timed or not game.pool_known:
            continue
        for ctx, target in positions(game, formats[game.match], teams[game.match], ref, lanes, catalog):
            result = decision(ctx, include_choice=True)
            row = groups[ctx.phase]
            # 未见英雄和无可行方案均留在分母。
            row["tests"] += 1
            row["in_pool"] += target in catalog
            row["covered"] += bool(result.options)
            row["hit5"] += target in result.shortlist[:5]
            if ctx.turn >= 11:
                occupied = occupied_lanes(ctx)
                if occupied is None:
                    ban_audit["unverified"] += 1
                    continue
                for index, option in enumerate(result.options):
                    ban_audit["options"] += 1
                    if option.lanes[0] in occupied:
                        ban_audit["occupied"] += 1
                        ban_audit["first_occupied"] += index == 0
    return dict(before=ref.decision_date, games=data.games, known=data.known, heroes=len(catalog),
                phases=groups, second_ban=ban_audit)


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
