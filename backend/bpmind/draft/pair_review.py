"""逐手评审的本地依据。规则和历史查询均在模型请求前完成。"""

from kpl_core.rules import WINDOWS, blocked_by_pick

from ..history.advice import season_for
from ..history.temporal import Support
from ..model.connection import CoachError
from ..schemas import Context, DraftReviewRequest, PairFact, PairOption, PairReviewResult, ReviewRoute, ReviewStrategy
from .decision import decision
from .lanes import LANES, contested, double_pick, lineup_note, recommendation_gaps
from .late import fill_history
from .scoring import next_pick_side


def _opposing_pool(request: DraftReviewRequest, names: dict[str, str]) -> set[str]:
    ctx = request.context
    if len(names) != len(request.roster):
        raise CoachError(422, "评审图鉴中有重复英雄。")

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
            raise CoachError(422, "已确认英雄与评审图鉴不符。")
        target = action.side if action.kind == "pick" else ("red" if action.side == "blue" else "blue")
        if hero in spent[target]:
            raise CoachError(422, "已确认的禁选与前局消耗冲突。")
        occupied.update(blocked_by_pick(hero) if action.kind == "pick" else {hero})

    # 前局消耗已按当前阵营映射。不能从双方共有池反推对手的独有英雄。
    free = names.keys() - occupied
    own = free - spent[ctx.side]
    opponent = free - spent["red" if ctx.side == "blue" else "blue"]
    legal = own if ctx.kind == "pick" else opponent
    if {h.id: h.name for h in ctx.legal_heroes} != {h: names[h] for h in legal}:
        raise CoachError(422, "评审图鉴和本手合法池不一致。")
    shared = ctx.shared_pick_ids
    if (expected and shared is None) or (shared is not None and set(shared) != own & opponent):
        raise CoachError(422, "双方共有池与前局消耗不一致。")
    return opponent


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


def _position(ctx: Context, data):
    own = "蓝方" if ctx.side == "blue" else "红方"
    if double_pick(ctx):
        rows = [f"第 {ctx.game} 局第 {ctx.turn}–{ctx.turn + 1} 手，{own}连选。"]
    else:
        action = "禁用" if ctx.kind == "ban" else "选用"
        rows = [f"第 {ctx.game} 局第 {ctx.turn} 手，{own}{action}。"]
        if ctx.kind == "ban":
            first = "己方" if next_pick_side(ctx) == ctx.side else "对方"
            rows.append(f"本轮禁用结束后由{first}先选。")
        elif ctx.turn in (7, 9, 19):
            rows.append(f"连选首位已确认{ctx.history[-1].hero}，仅补一人。")
        elif ctx.turn == 20:
            rows.append("红方末选后双方锁阵。")
    for side, label in (("blue", "蓝方"), ("red", "红方")):
        heroes = [a.hero for a in ctx.history if a.side == side and a.kind == "pick"]
        rows.append(label + ("已选" + "、".join(heroes) if heroes else "尚未选人") + "。")
    if ref := ctx.bp_reference:
        start = data.start if data and data.start else ref.since
        rows.append(f"偏好统计范围 [{start}, {ref.cutoff})。")
    return "".join(rows)


def _history_fact(key, role, text, brief, evidence: list[Support | None]) -> PairFact:
    """一条事实若包含多项统计，按其中最弱的证据限制引用。"""
    usable = all(item and item.reliable for item in evidence)
    grades = "/".join(item.tier if item else "无" for item in evidence)
    label = f"时效 {grades}" + ("，仅供背景参考" if not usable else "")
    fact = PairFact(id=key, role=role, text=f"{text}（{label}）", backgroundOnly=not usable)
    fact._brief = f"{brief}[{grades}]"
    return fact


def prepare_review(request: DraftReviewRequest) -> PairReviewResult:
    ctx = request.context
    names = {h.id: h.name for h in request.roster}
    pool = _opposing_pool(request, names)
    plan = decision(ctx)
    if not plan.options:
        return PairReviewResult(status="empty", source=plan.source, options=[], reviews=[])

    ctx = fill_history(ctx)
    ban, pair = ctx.kind == "ban", double_pick(ctx)
    other = "red" if ctx.side == "blue" else "blue"
    gaps = recommendation_gaps(ctx, other)
    own_gaps = recommendation_gaps(ctx, ctx.side)
    # 只标记在所有可行排法里都已占用的位置。
    filled = frozenset() if isinstance(own_gaps, str) else frozenset(LANES).difference(*own_gaps)
    enemy_gaps = None if isinstance(gaps, str) else frozenset().union(*gaps)
    targets = contested(ctx)
    data = season_for(ctx.bp_reference) if ctx.lane_sample else None
    support = (ctx.lane_sample or {}).get("counts", {})
    enemies = [a for a in ctx.history if a.side == other and a.kind == "pick"]
    own_id, other_id = ctx.blue_team_id, ctx.red_team_id
    if ctx.side == "red":
        own_id, other_id = other_id, own_id
    options = []
    contests, legal_counts, fit_counts = [], [], []
    for number, option in enumerate(plan.options[:3], 1):
        key = f"p{number}"
        ids = option.hero_ids
        facts = []

        def add(suffix, role, text, brief, evidence=None):
            if evidence is not None:
                facts.append(_history_fact(f"{key}_{suffix}", role, text, brief, evidence))
                return
            fact = PairFact(id=f"{key}_{suffix}", role=role, text=text)
            fact._brief = brief
            facts.append(fact)

        fit = []
        for hero, lane in zip(ids, option.lanes, strict=True):
            n = support.get(hero, {}).get(lane)
            role = "主分路" if lane == next(iter(support.get(hero, {})), None) else "次分路"
            fit.append(f"{names[hero]}走{lane}" + (f"（{role} {n} 局）" if n else ""))
        if ban:
            if isinstance(own_gaps, str):
                reserve = f"己方{own_gaps}，留用价值未知"
            elif ids[0] in targets:
                reserve = "己方也可选并补位，禁用后双方均不能选"
            elif ctx.shared_pick_ids is not None and ids[0] not in ctx.shared_pick_ids:
                reserve = "己方前局已使用，不能留抢"
            else:
                reserve = "不适配己方当前空位"
            add("fit", "lineup", f"若放出，{fit[0]}可补对方空位。{reserve}。",
                f"对方可补位 {reserve}")
        else:
            complete = ctx.turn >= 18
            label = "可补齐五路" if complete else ("可同时补位" if pair else "可补己方空位")
            note = lineup_note(ctx, option.lanes)
            assumption = f"，{note}" if note else ""
            add("fit", "lineup", "、".join(fit) + f"{assumption}，{label}。",
                ("齐五路" if complete else "可补位") + assumption)
        contest_lanes = legal = fits = missing = None
        if ctx.turn == 20:
            contest_lanes = frozenset()
            contests.append(0)
            add("contest", "opponent", "双方争抢点：无。蓝方已锁阵，红方末选后不再选人。", "争抢:无 蓝方已锁阵")
        elif isinstance(gaps, str) or (ban and isinstance(own_gaps, str)):
            contests.append(None)
            reason = f"对方{gaps}" if isinstance(gaps, str) else f"己方{own_gaps}"
            add("contest", "opponent", f"双方争抢点：未知。{reason}。", f"争抢未知，{reason}")
        else:
            contest_lanes = frozenset(lane for h, lane in zip(ids, option.lanes, strict=True) if h in targets)
            contests.append(len(contest_lanes))
            shared = "、".join(names[h] for h in ids if h in targets) or "无"
            lanes = "或".join("、".join(gap) for gap in gaps)
            add("contest", "opponent", f"双方争抢点：{shared}。对方空位为{lanes}。", f"争抢:{shared} 空位:{lanes}")
        if ctx.turn in (18, 19):
            text, legal, fits, missing = _last_pick(ctx, pool, ids, gaps)
            legal_counts.append(legal)
            fit_counts.append(fits)
            detail = f"适配{fits} 缺样本{missing}" if fits is not None else "适配未知"
            add("last", "opponent", text, f"红末选合法{legal} {detail}")

        matchup_actors, team_games = None, {}
        if data and data.games and all(data.names.get(h) == names[h] for h in ids):
            if pair:
                pair_ids = tuple(sorted(ids))
                games = data.together[pair_ids]
                evidence = [data.evidence("duo", *pair_ids)]
                detail = f"两名候选在参考期 {data.games} 局普通局中同队 {games} 局。"
                brief = f"全赛事同队{games}/{data.games}局"
                window = WINDOWS.index((ctx.turn, ctx.turn + 1)) + 1
                if data.windows[window]:
                    evidence.append(data.evidence("joint", window, pair_ids))
                    joint = data.double_games[window, pair_ids]
                    detail += f"在第 {ctx.turn}–{ctx.turn + 1} 手一起选出 {joint} 局。"
                    brief += f" 同轮双选{joint}局"
                if data.team_mass[own_id]:
                    evidence.append(data.evidence("team_pair", own_id, *pair_ids))
                    used = data.team_pair_games[own_id, pair_ids]
                    detail += f"{data.teams[own_id]}在参考期内同一局使用这两人 {used} 次。"
                    brief += f" 己方同局选用{used}次"
                add("duo", "lineup", detail, brief, evidence)
            elif ctx.turn in (7, 9, 19) and data.names.get(ctx.history[-1].hero_id) == ctx.history[-1].hero:
                prior = ctx.history[-1]
                pair_ids = tuple(sorted([ids[0], prior.hero_id]))
                games = data.together[pair_ids]
                add("duo", "lineup", f"{names[ids[0]]}与已选{prior.hero}在参考期 {data.games} 局普通局中同队 {games} 局。",
                    f"与{prior.hero}同队{games}/{data.games}局", [data.evidence("duo", *pair_ids)])
            for team, label, role in ((own_id, "己方", "lineup"), (other_id, "对方", "opponent")):
                if team in data.teams:
                    counts = [data.team_appearances[team, h, lane] for h, lane in zip(ids, option.lanes, strict=True)]
                    evidence = [data.evidence("team", team, h, lane)
                                for h, lane in zip(ids, option.lanes, strict=True)]
                    if all(item and item.reliable for item in evidence):
                        team_games[role] = sum(counts)
                    usage = [f"{names[h]}走{lane} {count} 局"
                             for h, lane, count in zip(ids, option.lanes, counts, strict=True)]
                    add(role, role, f"{label}{data.teams[team]}参考期记录，" + "、".join(usage) + "。",
                        f"{label}{data.teams[team]}各自出场{'/'.join(map(str, counts))}局", evidence)
            # 只引用候选后选的方向，取有最多对阵样本的一对，不反推克制。
            pairs = ((h, a.hero_id) for h in ids for a in enemies if data.names.get(a.hero_id) == a.hero)
            matchup = max(pairs, key=data.versus.__getitem__, default=None)
            if not ban and matchup and (total := data.meetings[matchup]):
                hero, enemy = matchup
                matchup_actors = (option.lanes[ids.index(hero)], data.names[enemy])
                add("versus", "opponent", f"{names[hero]}后选对阵{data.names[enemy]} {total} 局，"
                    f"{names[hero]}一方 {data.victories[matchup]} 胜。",
                    f"{names[hero]}后选对{data.names[enemy]} {data.victories[matchup]}胜/{total}局",
                    [data.evidence("versus", *matchup)])
        candidate = PairOption(id=key, heroIds=ids, lanes=option.lanes, title=option.title, facts=facts)
        candidate._ban = ban
        candidate._team_games = team_games
        candidate._matchup = matchup_actors
        candidate._contest_lanes = contest_lanes
        candidate._last_fits = fits
        candidate._last_legal = legal
        candidate._last_missing = missing
        candidate._filled = filled if ban else filled.union(option.lanes)
        if ctx.turn == 18:
            candidate._filled = frozenset(LANES)
        candidate._enemy_gaps = enemy_gaps
        options.append(candidate)
    position = _position(ctx, data)
    source = position + plan.source
    if data and data.games:
        source += "时效 S/A/B/C 分别对应近 30/90/180/365 天，按证据出现顺序标注。"
    result = PairReviewResult(status="local", source=source, options=options, reviews=[])
    result._turn = ctx.turn
    # 滚动窗口题面已注明参考时段。排序权重与同轮机会数供教练核对，不作为角色可引用的战术证据。
    result._position = position if data else result.source
    result._enemies = tuple(a.hero for a in enemies)

    def series(values):
        return "未知" if None in values else " / ".join(map(str, values))

    comparison = f"按候选顺序，争抢人数 {series(contests)}"
    if legal_counts:
        comparison += f"，红方末选合法人数 {series(legal_counts)}，主分路可补位人数 {series(fit_counts)}"
    result._comparison = comparison + "。"
    return result


def review_route(turn: int, strategy: ReviewStrategy, prepared: PairReviewResult) -> ReviewRoute:
    """只用调用前可见的事实分流。单双路径使用完全相同的候选、核验和总输出上限。"""
    options = prepared.options

    def route(execution, reason):
        return ReviewRoute(turn=turn, strategy=strategy, execution=execution, reason=reason)

    if not options:
        return route("local", "暂无可核对的候选。")
    if strategy == "dual":
        return route("dual", "阵容和对手分析分别独立评审。")
    if strategy == "single":
        return route("single", "一次请求同时分析阵容与对手。")
    if len(options) < 2:
        return route("single", "只有一个可核对的方案。")
    for field, reason in (("_last_legal", "红方末选合法人数不同。"), ("_last_fits", "红方末选可补位人数不同。")):
        known = {getattr(o, field) for o in options} - {None}
        if len(known) > 1:
            return route("dual", reason)
    if len({len(o._contest_lanes) for o in options if o._contest_lanes is not None}) > 1:
        return route("dual", "禁用对己方留抢的影响不同。" if options[0]._ban else "可同时争抢的人数不同。")
    # 只比较通过时效和样本量核验的分路出场数，只在两边都有明确且不同的最高项时拆开请求。
    if all(len(o._team_games) == 2 for o in options):
        leaders = []
        for role in ("lineup", "opponent"):
            high = max(o._team_games[role] for o in options)
            leaders.append({o.id for o in options if o._team_games[role] == high and high > 0})
        if all(leaders) and leaders[0].isdisjoint(leaders[1]):
            return route("dual", "两队分路出场合计最高的候选不同。")
    return route("single", "现有争抢、分路出场和末选依据未触发独立评审。")


def compare_choices(lineup: PairOption, opponent: PairOption, names: dict[str, str]) -> str:
    """只比较两位评审实际选中的组合。对比数字不代表模型的选择理由。"""
    lines = []
    left, right = set(lineup.lanes), set(opponent.lanes)
    if left != right:
        def unique_lanes(lanes):
            return "、".join(lane for lane in LANES if lane in lanes)

        verb = "封锁对方" if lineup._ban else "多补"
        lines.append(f"阵容方案{verb}{unique_lanes(left - right)}，对手分析方案{verb}{unique_lanes(right - left)}。")

    def targets(option):
        return {hero for hero, lane in zip(option.hero_ids, option.lanes, strict=True)
                if lane in option._contest_lanes}

    def listing(ids):
        return "、".join(sorted(names[h] for h in ids)) or "无"

    if lineup._contest_lanes is None or opponent._contest_lanes is None:
        lines.append("分路信息不足，争抢点未知。")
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
