"""第 18 手的分路证据。只对缺失的已选分路补充滚动窗口记录。"""

import sqlite3

from ..history.advice import HALF_LIFE, Season, season_for, snapshot
from ..history.temporal import DRAFT_WINDOWS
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
    return season_for(ctx.bp_reference)


def _lane_prior(prior, cutoff, hero):
    """仅在该英雄缺少出场样本时扩窗。已有分路冲突不能靠旧记录覆盖。"""
    if prior.start is None:
        return prior
    for days in DRAFT_WINDOWS:
        if prior.pick_games[hero] >= 3:
            break
        if days > (cutoff - prior.start).days:
            try:
                prior = snapshot(cutoff, days, HALF_LIFE)
            except (ImportError, OSError, sqlite3.Error, ValueError, KeyError):
                break
    return prior


def fill_history(ctx: Context) -> Context:
    """仅补己方已选英雄缺失的分路。至少三局且过半，不能据此增加候选英雄。"""
    prior = prior_for(ctx)
    if not prior:
        return ctx
    history = list(ctx.history)
    for i, action in enumerate(history):
        h = action.hero_id
        if action.kind != "pick" or action.side != ctx.side or action.lanes:
            continue
        data = _lane_prior(prior, ctx.bp_reference.cutoff, h)
        if data.names.get(h) != action.hero:
            continue
        for lane, games in data.lane_games.get(h, {}).items():
            if games >= 3 and games * 2 > data.pick_games[h]:
                history[i] = action.model_copy(update={"lanes": [lane]})
                break
    return ctx.model_copy(update={"history": history})
