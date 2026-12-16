"""双选会商的本地依据。规则和历史查询均在模型请求前完成。"""

import sqlite3
from collections import Counter

from kpl_core.rules import blocked_by_pick

from ..history.advice import season
from ..model.connection import CoachError
from ..schemas import Context, PairFact, PairOption, PairReviewRequest, PairReviewResult
from .decision import decision
from .lanes import LANES, contested, recommendation_gaps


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
        return text + "未知。", len(remaining), None, None
    counts = ctx.lane_sample["counts"]
    available = {lane for gap in gaps for lane in gap}
    fits = sum(next(iter(counts[h])) in available for h in remaining if counts.get(h))
    missing = sum(not counts.get(h) for h in remaining)
    return text + f" {fits} 名，另有 {missing} 名缺少分路样本。", len(remaining), fits, missing


def _position(ctx):
    own = "蓝方" if ctx.side == "blue" else "红方"
    rows = [f"第 {ctx.game} 局第 {ctx.turn}–{ctx.turn + 1} 手，{own}连选。"]
    for side, label in (("blue", "蓝方"), ("red", "红方")):
        heroes = [a.hero for a in ctx.history if a.side == side and a.kind == "pick"]
        rows.append(label + ("已选" + "、".join(heroes) if heroes else "尚未选人") + "。")
    if ref := ctx.bp_reference:
        start = ref.since if ref.league_id or ref.start or ref.before else ref.cutoff.replace(month=1, day=1)
        rows.append(f"统计范围 [{start}, {ref.cutoff})。")
    return "".join(rows)


def prepare_review(request: PairReviewRequest) -> PairReviewResult:
    ctx = request.context
    names = {h.id: h.name for h in request.roster}
    pool = _opposing_pool(request, names)
    plan = decision(ctx)
    if not plan.options:
        return PairReviewResult(status="empty", source=plan.source, options=[], reviews=[])

    other = "red" if ctx.side == "blue" else "blue"
    gaps = recommendation_gaps(ctx, other)
    own_gaps = recommendation_gaps(ctx, ctx.side)
    # 只标记在所有可行排法里都已占用的位置。
    filled = frozenset() if isinstance(own_gaps, str) else frozenset(LANES).difference(*own_gaps)
    enemy_gaps = None if isinstance(gaps, str) else frozenset().union(*gaps)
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
    contests, legal_counts, fit_counts = [], [], []
    for number, option in enumerate(plan.options, 1):
        key = f"p{number}"
        ids = option.hero_ids
        facts = []

        def add(suffix, role, text, brief):
            fact = PairFact(id=f"{key}_{suffix}", role=role, text=text)
            fact._brief = brief
            facts.append(fact)

        fit, samples = [], []
        for hero, lane in zip(ids, option.lanes, strict=True):
            n = support.get(hero, {}).get(lane)
            samples.append(str(n or "未知"))
            fit.append(f"{names[hero]}走{lane}" + (f"（主分路 {n} 局）" if n else ""))
        add("fit", "lineup", "、".join(fit) + ("，可补齐五路。" if ctx.turn == 18 else "，可同时补位。"),
            ("齐五路" if ctx.turn == 18 else "可补位") + " 分路局数" + "/".join(samples))
        contest_lanes = legal = fits = missing = None
        if isinstance(gaps, str):
            contests.append(None)
            add("contest", "opponent", f"双方争抢点：未知。对方{gaps}。", f"争抢未知，对方{gaps}")
        else:
            contest_lanes = frozenset(lane for h, lane in zip(ids, option.lanes, strict=True) if h in targets)
            contests.append(len(contest_lanes))
            shared = "、".join(names[h] for h in ids if h in targets) or "无"
            lanes = "或".join("、".join(gap) for gap in gaps)
            add("contest", "opponent", f"双方争抢点：{shared}。对方空位为{lanes}。", f"争抢:{shared} 空位:{lanes}")
        if ctx.turn == 18:
            text, legal, fits, missing = _last_pick(ctx, pool, ids, gaps)
            legal_counts.append(legal)
            fit_counts.append(fits)
            detail = f"适配{fits} 缺样本{missing}" if fits is not None else "适配未知"
            add("last", "opponent", text, f"红末选合法{legal} {detail}")

        matchup_actors = None
        if data and data.games and all(data.names.get(h) == names[h] for h in ids):
            games = data.together[tuple(sorted(ids))]
            add("duo", "lineup", f"两名候选在当年 {data.games} 局普通局中同队 {games} 局。", f"全赛事同队{games}/{data.games}局")
            for team, label, role in ((own_id, "己方", "lineup"), (other_id, "对方", "opponent")):
                if team in data.teams:
                    counts = [str(appearances[team, h, lane]) for h, lane in zip(ids, option.lanes, strict=True)]
                    usage = [f"{names[h]}走{lane} {count} 局"
                             for h, lane, count in zip(ids, option.lanes, counts, strict=True)]
                    add(role, role, f"{label}{data.teams[team]}当年记录，" + "、".join(usage) + "。",
                        f"{label}{data.teams[team]}各自出场{'/'.join(counts)}局")
            # 只引用候选后选的方向，取有最多对阵样本的一对，不反推克制。
            pairs = ((h, a.hero_id) for h in ids for a in enemies if data.names.get(a.hero_id) == a.hero)
            matchup = max(pairs, key=data.meetings.__getitem__, default=None)
            if matchup and (total := data.meetings[matchup]):
                hero, enemy = matchup
                matchup_actors = (option.lanes[ids.index(hero)], data.names[enemy])
                add("versus", "opponent", f"{names[hero]}后选对阵{data.names[enemy]} {total} 局，"
                    f"{names[hero]}一方 {data.victories[matchup]} 胜。",
                    f"{names[hero]}后选对{data.names[enemy]} {data.victories[matchup]}胜/{total}局")
        candidate = PairOption(id=key, heroIds=ids, lanes=option.lanes, title=option.title, facts=facts)
        candidate._matchup = matchup_actors
        candidate._contest_lanes = contest_lanes
        candidate._last_fits = fits
        candidate._last_legal = legal
        candidate._last_missing = missing
        candidate._filled = filled.union(option.lanes)
        candidate._enemy_gaps = enemy_gaps
        options.append(candidate)
    position = _position(ctx)
    result = PairReviewResult(status="local", source=position + plan.source, options=options, reviews=[])
    # 年度题面已注明参考时段。排序权重与同轮机会数供教练核对，不作为角色可引用的战术证据。
    result._position = position if data else result.source
    result._enemies = tuple(a.hero for a in enemies)

    def series(values):
        return "未知" if None in values else " / ".join(map(str, values))

    comparison = f"按候选顺序，争抢人数 {series(contests)}"
    if legal_counts:
        comparison += f"，红方末选合法人数 {series(legal_counts)}，主分路可补位人数 {series(fit_counts)}"
    result._comparison = comparison + "。"
    return result


def compare_choices(lineup: PairOption, opponent: PairOption, names: dict[str, str]) -> str:
    """只比较两位评审实际选中的组合。对比数字不代表模型的选择理由。"""
    lines = []
    left, right = set(lineup.lanes), set(opponent.lanes)
    if left != right:
        def unique_lanes(lanes):
            return "、".join(lane for lane in LANES if lane in lanes)

        lines.append(f"阵容方案多补{unique_lanes(left - right)}，对手分析方案多补{unique_lanes(right - left)}。")

    def targets(option):
        return {hero for hero, lane in zip(option.hero_ids, option.lanes, strict=True)
                if lane in option._contest_lanes}

    def listing(ids):
        return "、".join(sorted(names[h] for h in ids)) or "无"

    if lineup._contest_lanes is None or opponent._contest_lanes is None:
        lines.append("对方分路不明，争抢点未知。")
    else:
        a, b = targets(lineup), targets(opponent)
        if a == b:
            lines.append(f"两组都争抢{listing(a)}。" if a else "两组均无争抢点。")
        else:
            lines.append(f"阵容方案的争抢点为{listing(a)}，对手分析方案的争抢点为{listing(b)}。")

    if lineup._last_legal is not None and opponent._last_legal is not None:
        def counts(label, a, b):
            if a is None or b is None:
                return label + "未知"
            if a == b:
                return f"{label}均为 {a} 名"
            return f"{label}分别为 {a} 名（阵容）和 {b} 名（对手分析）"

        pool = counts("红方末选合法英雄", lineup._last_legal, opponent._last_legal)
        fits = counts("主分路可补位", lineup._last_fits, opponent._last_fits)
        lines.append(f"{pool}，{fits}。")
        if lineup._last_missing != opponent._last_missing:
            lines.append(counts("缺分路样本", lineup._last_missing, opponent._last_missing) + "。")
    return "".join(lines)
