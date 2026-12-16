"""双选会商的本地依据。规则和历史查询均在模型请求前完成。"""

import sqlite3
from collections import Counter

from kpl_core.rules import blocked_by_pick

from ..history.advice import season
from ..model.connection import CoachError
from ..schemas import Context, PairFact, PairOption, PairReviewRequest, PairReviewResult
from .decision import decision
from .lanes import contested, recommendation_gaps


def _opposing_pool(request: PairReviewRequest, names: dict[str, str]) -> set[str]:
    ctx = request.context
    if len(names) != len(request.roster):
        raise CoachError(422, "会商图鉴中有重复英雄。")

    # 回放只用参考期冻结的图鉴。已公开但不在参考期的英雄不能据此加入候选池。
    frozen = ctx.bp_reference is not None and not ctx.bp_reference.live
    expected = (ctx.game - 1) * 5 if ctx.global_bp else 0
    spent = {"blue": set(), "red": set()}
    for side, picks in (("blue", request.blue_spent), ("red", request.red_spent)):
        if len(picks) != expected:
            raise CoachError(422, "双方前局选用数与全局 BP 进度不符。")
        for hero in picks:
            if hero in spent[side] or (not frozen and hero not in names):
                raise CoachError(422, "前局选用有重复形态或图鉴外英雄。")
            spent[side].update(blocked_by_pick(hero))

    occupied = set()
    for action in ctx.history:
        hero = action.hero_id
        if (hero in names and names[hero] != action.hero) or (not frozen and hero not in names):
            raise CoachError(422, "已确认英雄与会商图鉴不符。")
        target = action.side if action.kind == "pick" else ("red" if action.side == "blue" else "blue")
        if hero in spent[target]:
            raise CoachError(422, "已确认的禁选与前局消耗冲突。")
        occupied.update(blocked_by_pick(hero) if action.kind == "pick" else {hero})

    # 前局消耗已按当前阵营映射。不能从双方共有池反推对手的独有英雄。
    free = names.keys() - occupied
    legal = free - spent[ctx.side]
    opponent = free - spent["red" if ctx.side == "blue" else "blue"]
    if {h.id: h.name for h in ctx.legal_heroes} != {h: names[h] for h in legal}:
        raise CoachError(422, "会商图鉴和本手合法池不一致。")
    shared = ctx.shared_pick_ids
    if (expected and shared is None) or (shared is not None and set(shared) != legal & opponent):
        raise CoachError(422, "双方共有池与前局消耗不一致。")
    return opponent


def _annual_data(ctx: Context):
    ref = ctx.bp_reference
    if not ctx.lane_sample or not ref or ref.league_id or ref.start or ref.before:
        return None
    try:
        return season(ref.cutoff)
    except (ImportError, OSError, sqlite3.Error, ValueError, KeyError):
        return None


def _last_pick(ctx, pool, ids, gaps):
    remaining = pool.difference(*(blocked_by_pick(h) for h in ids))
    text = f"红方末选合法英雄 {len(remaining)} 名，主分路可补位"
    if isinstance(gaps, str) or not ctx.lane_sample or not ctx.lane_sample["games"]:
        return text + "未知。"
    counts = ctx.lane_sample["counts"]
    available = {lane for gap in gaps for lane in gap}
    fits = sum(next(iter(counts[h])) in available for h in remaining if counts.get(h))
    missing = sum(not counts.get(h) for h in remaining)
    return text + f" {fits} 名，另有 {missing} 名缺少分路样本。"


def _source(ctx, basis):
    own = "蓝方" if ctx.side == "blue" else "红方"
    rows = [f"第 {ctx.game} 局第 {ctx.turn}–{ctx.turn + 1} 手，{own}连选。"]
    for side, label in (("blue", "蓝方"), ("red", "红方")):
        heroes = [a.hero for a in ctx.history if a.side == side and a.kind == "pick"]
        rows.append(label + ("已选" + "、".join(heroes) if heroes else "尚未选人") + "。")
    if ref := ctx.bp_reference:
        start = ref.since if ref.league_id or ref.start or ref.before else ref.cutoff.replace(month=1, day=1)
        rows.append(f"统计范围 [{start}, {ref.cutoff})。")
    return "".join(rows) + basis


def prepare_review(request: PairReviewRequest) -> PairReviewResult:
    ctx = request.context
    names = {h.id: h.name for h in request.roster}
    pool = _opposing_pool(request, names)
    plan = decision(ctx)
    if not plan.options:
        return PairReviewResult(status="empty", source=plan.source, options=[], reviews=[])

    other = "red" if ctx.side == "blue" else "blue"
    gaps = recommendation_gaps(ctx, other)
    targets = contested(ctx)
    data = _annual_data(ctx)
    support = (ctx.lane_sample or {}).get("counts", {})
    enemies = [a for a in ctx.history if a.side == other and a.kind == "pick"]
    own_id, other_id = ctx.blue_team_id, ctx.red_team_id
    if ctx.side == "red":
        own_id, other_id = other_id, own_id
    # 原始出场按选手拆行，战队口径仅跨选手求和，不混用时间衰减权重。
    appearances = Counter()
    if data and (own_id or other_id):
        for (team, hero, lane, _), games in data.appearances.items():
            if team in (own_id, other_id):
                appearances[team, hero, lane] += games
    options = []
    for number, option in enumerate(plan.options, 1):
        key = f"p{number}"
        ids = option.hero_ids
        facts = []

        def add(suffix, role, text):
            facts.append(PairFact(id=f"{key}_{suffix}", role=role, text=text))

        fit = []
        for hero, lane in zip(ids, option.lanes, strict=True):
            n = support.get(hero, {}).get(lane)
            fit.append(f"{names[hero]}走{lane}" + (f"（主分路 {n} 局）" if n else ""))
        add("fit", "lineup", "、".join(fit) + ("，可补齐五路。" if ctx.turn == 18 else "，可同时补位。"))
        if isinstance(gaps, str):
            add("contest", "opponent", f"双方争抢点：未知。对方{gaps}。")
        else:
            shared = "、".join(names[h] for h in ids if h in targets) or "无"
            lanes = "或".join("、".join(gap) for gap in gaps)
            add("contest", "opponent", f"双方争抢点：{shared}。对方空位为{lanes}。")
        if ctx.turn == 18:
            add("last", "opponent", _last_pick(ctx, pool, ids, gaps))

        if data and data.games and all(data.names.get(h) == names[h] for h in ids):
            games = data.together[tuple(sorted(ids))]
            add("duo", "lineup", f"两名候选在当年 {data.games} 局普通局中同队 {games} 局。")
            for team, label, role in ((own_id, "己方", "lineup"), (other_id, "对方", "opponent")):
                if team in data.teams:
                    usage = [f"{names[h]}走{lane} {appearances[team, h, lane]} 局"
                             for h, lane in zip(ids, option.lanes, strict=True)]
                    add(role, role, f"{label}{data.teams[team]}当年记录，" + "、".join(usage) + "。")
            # 只引用候选后选的方向，取有最多对阵样本的一对，不反推克制。
            pairs = ((h, a.hero_id) for h in ids for a in enemies if data.names.get(a.hero_id) == a.hero)
            matchup = max(pairs, key=data.meetings.__getitem__, default=None)
            if matchup and (total := data.meetings[matchup]):
                hero, enemy = matchup
                add("versus", "opponent", f"{names[hero]}后选对阵{data.names[enemy]} {total} 局，"
                    f"{names[hero]}一方 {data.victories[matchup]} 胜。")
        options.append(PairOption(id=key, heroIds=ids, lanes=option.lanes, title=option.title, facts=facts))
    return PairReviewResult(status="local", source=_source(ctx, plan.source), options=options, reviews=[])
