"""第 18 手的分路证据。上一年只提供冷启动先验，不改年度事实或可选池。"""

from ..history.advice import Season, quarter_before
from ..schemas import Context

COLD_GAMES = 60


def late_draft(ctx: Context) -> bool:
    return bool(ctx.turn == 18 and ctx.bp_reference and ctx.bp_reference.uses_season and ctx.lane_sample)


def supported(lanes, counts):
    """保留主分路。次分路至少三局，且不低于主分路局数的四分之一。"""
    if not counts:
        return lanes[:1]
    return [lane for lane in lanes if lane == lanes[0] or
            (counts.get(lane, 0) >= 3 and counts[lane] * 4 >= max(counts.values()))]


def prior_for(ctx: Context) -> Season | None:
    if not late_draft(ctx):
        return None
    sample = ctx.lane_sample
    year = ctx.bp_reference.cutoff.year
    if sample["league"] != str(year) or not 0 < sample["games"] < COLD_GAMES:
        return None
    return quarter_before(year)


def fill_history(ctx: Context) -> Context:
    """仅补己方已选英雄缺失的分路。至少三局且过半，不能据此增加候选英雄。"""
    prior = prior_for(ctx)
    if not prior:
        return ctx
    history = list(ctx.history)
    for i, action in enumerate(history):
        h = action.hero_id
        if (action.kind != "pick" or action.side != ctx.side or action.lanes
                or prior.names.get(h) != action.hero):
            continue
        for lane, games in prior.lane_games.get(h, {}).items():
            if games >= 3 and games * 2 > prior.pick_games[h]:
                history[i] = action.model_copy(update={"lanes": [lane]})
                break
    return ctx.model_copy(update={"history": history})
