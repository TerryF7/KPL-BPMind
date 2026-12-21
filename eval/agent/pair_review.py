"""双选会商的同题离线对照。只模拟模型响应，独立核对完整组合、红方末选和引用。"""

import asyncio
import json
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
from itertools import product
from math import ceil, prod, sqrt
from time import perf_counter
from types import SimpleNamespace

from langchain_core.messages import AIMessage

from analytics.decisions import replay
from analytics.events import events
from bpmind.draft.pair_review import prepare_review, review_route
from bpmind.history.advice import HALF_LIFE, calendar_season, season, snapshot
from bpmind.schemas import Action, BPReference, Context, DraftReviewRequest, Hero, RosterHero
from bpmind.services import telemetry
from kpl_core import dataset
from kpl_core.competitions import EVALUATION_HOLDOUT
from kpl_core.lanes import current_lanes
from kpl_core.rules import WINDOWS, blocked_by_pick

from eval.bp.structure import LANES, lane_reference, states
from eval.datasets.cohorts import cohorts
from eval.datasets.records import hero_names
from eval.recommendations.double import plans
from eval.recommendations.scenarios import occupied

SIDES = ("blue", "red")
# KPL-Dataset v0.3.0 的 matches.start_time 首日。只有 20260004 是正式留出集。
# 跨届检验限下列已核对普通局十禁和全局消耗的赛事，不扩大应用的参考赛事范围。
LEAGUE_START = {
    "20250002": "2025-06-05",
    "20250003": "2025-09-28",
    "20260001": "2026-01-14",
    "20260003": "2026-06-17",
    EVALUATION_HOLDOUT: "2026-10-02",
}
# 每组分别指定是否合并请求，以及单次输出上限。
BUDGETS = {"B": (True, 2000), "C": (False, 2000), "C_equal": (False, 1000), "B_equal": (True, 4000)}
MODES = tuple(BUDGETS)


def _request(ctx, roster, blue, red):
    spent = {x for h in blue + red for x in blocked_by_pick(h)}
    ctx.shared_pick_ids = [h.id for h in ctx.legal_heroes if h.id not in spent]
    return DraftReviewRequest(mode="draftReview", strategy="adaptive", context=ctx,
                              blueSpent=blue, redSpent=red, roster=roster)


def draft_windows(db, league, *, all_turns=False):
    """按赛事原始普通局顺序生成可还原的前缀。只将此前小局的选人计入战队消耗。"""
    if league not in LEAGUE_START:
        raise ValueError("不支持的评审赛事")
    for game, windows in replay_windows(db, league, LEAGUE_START[league], all_turns=all_turns):
        if not game.pool_known:
            raise ValueError("普通局全局消耗不明，不能静默筛除")
        yield game, windows


def replay_windows(db, league, start, *, all_turns=False):
    """全局消耗不明时返回空窗口，由评估入口决定报错或单列排除数。"""
    event, = events(db, league)
    formats = dict(db.execute("SELECT COALESCE(match_id, match_key), bo FROM matches WHERE league_id=?",
                              (event.id,)))
    cutoff = date.fromisoformat(min(g.day for g in event.games))
    if event.id != league or cutoff.isoformat() != start:
        raise ValueError("评审赛事或首日与冻结范围不符")
    ref = BPReference(decisionDate=cutoff.isoformat())
    names = calendar_season(cutoff).names
    sample = current_lanes(cutoff)
    catalog = {h: Hero(id=h, name=name, roles=[], lanes=list(sample["counts"].get(h, {})))
               for h, name in sorted(names.items())}
    roster = [RosterHero(id=h, name=v.name) for h, v in catalog.items()]
    spent = defaultdict(list)
    team_a = {}
    for game in event.drafts:
        if game.league != league or not game.timed or len(game.turns) != len(WINDOWS):
            raise ValueError("普通局赛事、时间或手序不符，不能静默筛除")
        blue, red = (t.id for t in game.teams)
        team_a.setdefault(game.match, blue)
        history = []
        windows = {}
        for state, selected in (replay(game) if game.pool_known else ()):
            turn = WINDOWS[state.number - 1][0]
            side = SIDES[state.side]
            if all_turns or turn in (6, 8, 18):
                phase = "双选" if turn in (6, 8, 18) else ("禁用" if state.kind == "ban" else "单选")
                ctx = Context(game=game.number, bestOf=formats[game.match], globalBP=True, gameVersion="未知",
                              turn=turn, side=side, kind=state.kind, phase=phase, history=history, bpReference=ref,
                              team="A" if game.teams[state.side].id == team_a[game.match] else "B",
                              blueTeamId=blue, redTeamId=red,
                              legalHeroes=[v for h, v in catalog.items() if h not in state.blocked])
                ctx._lane_sample = sample
                windows[turn] = _request(ctx, roster, spent[game.match, blue], spent[game.match, red])
            # 当前题已构造。空禁及无效禁用无法用模拟器动作表达，只截断本局的后续前缀。
            if not selected or state.blocked.intersection(selected):
                break
            # 首次亮出的新英雄只在已确认历史中可见，不扩充冻结候选池。
            for hid in selected:
                history.append(Action(side=side, kind=state.kind, heroId=hid, hero=event.heroes[hid],
                                      lanes=list(sample["counts"].get(hid, {})) if state.kind == "pick" else None))
        yield game, windows
        for team in game.teams:
            spent[game.match, team.id].extend(team.picks)


def annual(db, *, all_turns=False):
    """正式留出固定为年总全部普通局，缺任何窗口都停止。"""
    expected = len(WINDOWS) if all_turns else 3
    for _, windows in draft_windows(db, EVALUATION_HOLDOUT, all_turns=all_turns):
        if len(windows) != expected:
            raise ValueError("年总窗口数量不符")
        for request in windows.values():
            yield request, None


def simulation(db):
    """沿用双选模拟题原有筛选和匹配图。对手池用同一参考期英雄重建。"""
    tasks, edges, _ = plans(db, "finals")
    contexts = {t.case.game.id: t.case.context for t in tasks}
    batch, = cohorts(db, "finals")
    cutoff = batch.target[0].start[:10]
    ref = BPReference(decisionDate=cutoff, leagueId=batch.league, before=cutoff, start=batch.reference[0].start[:10],
                      matchIds=sorted({g.match for g in batch.reference}))
    counts, _ = lane_reference(db, batch)
    names = hero_names(db, [g.id for g in batch.reference])
    roster = [RosterHero(id=h, name=names[h]) for h in sorted(counts)]
    spent = defaultdict(list)
    for game, played, _ in states(db, batch):
        blue = spent[game.match, game.blue]
        red = spent[game.match, game.red]
        if game.id in contexts:
            ctx = contexts[game.id].model_copy(update={"bp_reference": ref})
            yield _request(ctx, roster, blue, red), edges[game.id]
        blue.extend(played.picks[0])
        red.extend(played.picks[1])


def _late(ctx, side):
    return ctx.turn == 18 and side == ctx.side and ctx.lane_sample and ctx.bp_reference and ctx.bp_reference.uses_season


def _eligible(ctx, hero, lanes):
    if not ctx.lane_sample:
        return lanes
    if not _late(ctx, ctx.side):
        return lanes[:1]
    counts = ctx.lane_sample["counts"].get(hero, {})
    return lanes[:1] + [lane for lane in lanes[1:] if counts.get(lane, 0) >= 3
                        and counts[lane] / max(counts.values()) >= .25]


def _gaps(ctx, side):
    """枚举已选英雄的一人一路排法，独立计算可行空位。"""
    picks = [a for a in ctx.history if a.side == side and a.kind == "pick"]
    choices = [p.lanes or () for p in picks]
    late = _late(ctx, side)
    if late and 0 < ctx.lane_sample["games"] < 60 and any(not lanes for lanes in choices):
        year = ctx.bp_reference.cutoff.year
        prior = season(ctx.bp_reference.cutoff) if ctx.lane_sample["league"] == str(year) else None
        for i, p in enumerate(picks):
            if choices[i] or not prior:
                continue
            data = prior
            cutoff = ctx.bp_reference.cutoff
            for days in (180, 365):
                if data.pick_games[p.hero_id] < 3 and (cutoff - data.start).days < days:
                    data = snapshot(cutoff, days, HALF_LIFE)
            if data.names.get(p.hero_id) == p.hero:
                choices[i] = [lane for lane, n in data.lane_games.get(p.hero_id, {}).items()
                              if n >= 3 and n > data.pick_games[p.hero_id] / 2]
    if any(not lanes for lanes in choices):
        return []
    if ctx.lane_sample is not None:
        # 参考期次数相同时仍按题面首分路锁定，只有主分路冲突才比较排法。
        primary = {lanes[0] for lanes in choices}
        if len(primary) == len(picks) and not late:
            return [tuple(lane for lane in LANES if lane not in primary)]
        counts = [ctx.lane_sample["counts"].get(p.hero_id) for p in picks]
    free = {}
    for allocation in product(*choices):
        if len(set(allocation)) != len(picks):
            continue
        gap = tuple(la for la in LANES if la not in allocation)
        if ctx.lane_sample is None:
            free[gap] = 1
        else:
            score = prod(sqrt(c[la] / max(c.values())) if c else 1.0
                         for c, la in zip(counts, allocation))
            free[gap] = max(score, free.get(gap, 0))
    if not free or ctx.lane_sample is None:
        return list(free)
    best = min(free, key=lambda g: (-free[g], g))
    if not late:
        return [best]
    supported = [_eligible(ctx, p.hero_id, lanes) for p, lanes in zip(picks, choices)]
    return [best] + [tuple(l for l in LANES if l not in assignment) for assignment in product(*supported)
                     if len(set(assignment)) == len(picks)]


def _pool(request, side):
    ctx = request.context
    used = request.blue_spent if side == "blue" else request.red_spent
    taken = occupied([a.hero_id for a in ctx.history])
    for h in used:
        taken.update(blocked_by_pick(h))
    return {h.id for h in request.roster} - taken


def audit(request, prepared, edges=None):
    ctx = request.context
    other = "blue" if ctx.side == "red" else "red"
    own, theirs = _pool(request, ctx.side), _pool(request, other)
    gaps, enemy_gaps = _gaps(ctx, ctx.side), _gaps(ctx, other)
    heroes = {h.id: h for h in ctx.legal_heroes}
    if ctx.kind == "ban":
        own, theirs, gaps, enemy_gaps = theirs, own, enemy_gaps, gaps
    if own != set(heroes):
        raise ValueError("冻结英雄池与本手合法池不符")
    for option in prepared.options:
        ids = option.hero_ids
        size = 2 if ctx.turn in (6, 8, 18) else 1
        if len(ids) != size or not set(ids) <= own or (size == 2 and ids[1] in blocked_by_pick(ids[0])):
            raise ValueError("非法组合")
        if (len(set(option.lanes)) != size or not any(set(option.lanes) <= set(g) for g in gaps)
                or any(la not in _eligible(ctx, h, heroes[h].lanes)
                       for h, la in zip(option.hero_ids, option.lanes))
                or (edges is not None and ids[1] not in edges[ids[0]])):
            raise ValueError("组合分路不可行")
        available = {lane for gap in enemy_gaps for lane in gap}
        contested = [heroes[h].name for h in ids if h in theirs and
                     available.intersection(heroes[h].lanes[:1] if ctx.lane_sample else heroes[h].lanes)]
        points = ("、".join(contested) or "无") if enemy_gaps or ctx.turn == 20 else "未知"
        if not any(f.id == option.id + "_contest" and f.text.startswith(f"双方争抢点：{points}。")
                   for f in option.facts):
            raise ValueError("争抢点与对手空位或消耗不符")
        if ctx.turn in (18, 19):
            pool = theirs.difference(*(blocked_by_pick(h) for h in ids))
            support = "未知。"
            if ctx.lane_sample and ctx.lane_sample["games"] and enemy_gaps:
                counts = ctx.lane_sample["counts"]
                primary = [next(iter(counts[h])) for h in pool if counts.get(h)]
                fits = sum(lane in available for lane in primary)
                support = f" {fits} 名，另有 {len(pool) - len(primary)} 名缺少分路样本。"
            expected = f"红方末选合法英雄 {len(pool)} 名，主分路可补位{support}"
            if not any(f.id == option.id + "_last" and f.text == expected for f in option.facts):
                raise ValueError("红方末选空间不匹配")


class Script:
    """同一按角色选择的脚本。单模型与双模型都要给出两个视角。"""

    def __init__(self, limit):
        self.limit = limit
        self.calls = []
        self.seen = set()

    def bind(self, *, response_format, max_tokens):
        name = response_format["json_schema"]["name"]
        schema = response_format["json_schema"]["schema"]
        if max_tokens != self.limit:
            raise ValueError("输出预算不一致")
        self.calls.append(name)

        async def invoke(messages):
            options = json.loads(messages[-1].content)["options"]

            for option in options:
                for role, facts in option["facts"].items():
                    if name != "PairCombined" and name.lower() != "pair" + role:
                        raise ValueError("角色收到了越权证据")
                    self.seen.update((option["id"], role, fid) for fid in facts)

            def select(role):
                # 阵容沿用排序第一。对手视角优先有具体争抢点的选项。
                option = options[0]
                if role == "opponent":
                    option = next((o for o in options if any(
                        fid.endswith("_contest") and not text.startswith(("争抢:无 ", "争抢未知"))
                        for fid, text in o["facts"][role].items())), option)
                refs = list(option["facts"][role])
                if role == "lineup":
                    actions = dict(setup="模拟先手", follow="模拟接团")
                else:
                    opponent = schema
                    if name == "PairCombined":
                        key = schema["properties"][role]["$ref"].rsplit("/", 1)[-1]
                        opponent = schema["$defs"][key]
                    field = opponent["properties"]["enemy"]
                    enemy = None if field.get("type") == "null" else field["anyOf"][0]["enum"][0]
                    actions = dict(enemy=enemy, threat="模拟压线", counter="模拟反打")
                return dict(optionId=option["id"], refs=refs[:3], focus=next(iter(option["lanes"])),
                            **actions, risk="模拟风险", response="模拟应对")

            if name == "PairCombined":
                payload = {role: select(role) for role in ("lineup", "opponent")}
            else:
                payload = select({"PairLineup": "lineup", "PairOpponent": "opponent"}[name])
            return AIMessage(content=json.dumps(payload, ensure_ascii=False), response_metadata={"status": "completed"})

        return SimpleNamespace(ainvoke=invoke)


def check_citations(prepared, reviews):
    """完整和部分交付都要逐条核验，不能用成功的另一侧掩盖错误。"""
    valid = {(o.id, f.role, f.id) for o in prepared.options for f in o.facts if not f.background_only}
    for review in reviews:
        refs = list(review.refs)
        if review.background_ref is not None:
            if review.role != "opponent" or review.background_ref != review.option_id + "_versus":
                raise ValueError("历史背景只能引用所选组合的对手交手记录")
            refs.append(review.background_ref)
        if len(set(refs)) != len(refs) or not 1 <= len(refs) <= 3:
            raise ValueError("评审引用重复或数量异常")
        if any((review.option_id, review.role, ref) not in valid for ref in refs):
            raise ValueError("评审引用跨角色或跨方案")
        prefix = review.option_id + "_"
        required = {prefix + ("fit" if review.role == "lineup" else "contest")}
        if review.role == "opponent" and (review.option_id, review.role, prefix + "last") in valid:
            required.add(prefix + "last")
        if not required.issubset(review.refs):
            raise ValueError("缺少补位、争抢或红方末选依据")


def check_reviews(prepared, result):
    if prepared.options != result.options:
        raise ValueError("会商改写了候选或证据")
    check_citations(prepared, result.reviews)
    if {r.role for r in result.reviews} != {"lineup", "opponent"}:
        raise ValueError("脚本未完成两项评审")
    if result.status != ("agree" if result.reviews[0].option_id == result.reviews[1].option_id else "disagree"):
        raise ValueError("评审分歧汇总错误")


async def exercise(prepared, mode, names):
    from bpmind.agent.pair_review import run_review

    single, limit = BUDGETS[mode]
    model = Script(limit)
    start = perf_counter()
    with telemetry.tracing() as trace:
        answer = await run_review(prepared, model, single=single, output_limit=model.limit, names=names)
    ms = (perf_counter() - start) * 1000
    if not len(model.calls) == trace.requests == (1 if single else 2):
        raise ValueError("模型调用次数或遥测记录不正确")
    if model.seen != {(o.id, f.role, f.id) for o in prepared.options for f in o.facts if not f.background_only}:
        raise ValueError("评审输入不完整")
    check_reviews(prepared, answer.pairReview)
    return answer.pairReview, trace.requests, ms


async def compare(samples):
    counts = Counter()
    stats = {k: Counter() for k in ("A", *MODES, "adaptive")}
    stats["A"]["calls"] = 0
    times = {k: [] for k in stats}
    for i, (request, edges) in enumerate(samples):
        turn = request.context.turn
        counts[f"turn_{turn}"] += 1
        start = perf_counter()
        prepared = prepare_review(request)
        shared_ms = (perf_counter() - start) * 1000
        audit(request, prepared, edges)
        counts["audited_pairs"] += len(prepared.options)
        if turn == 18:
            counts["audited_red_pools"] += len(prepared.options)
        times["A"].append(shared_ms)
        if not prepared.options:
            counts[f"empty_{turn}"] += 1
            for mode in (*MODES, "adaptive"):
                times[mode].append(shared_ms)
            continue

        # A 直接显示本地首组。各评审组共享准备开销，交替调度，均须核对原排序和证据。
        stats["A"]["delivered"] += 1
        adaptive = "C" if review_route(turn, request.strategy, prepared).execution == "dual" else "B"
        counts["dual_windows" if adaptive == "C" else "single_windows"] += 1
        offset = i % len(MODES)
        baseline = None
        citations = {}
        names = {h.id: h.name for h in request.roster}
        for mode in MODES[offset:] + MODES[:offset]:
            result, calls, ms = await exercise(prepared, mode, names)
            citations[mode] = {(r.option_id, r.role, ref) for r in result.reviews for ref in r.refs}
            lineup, opponent = (next(r for r in result.reviews if r.role == role) for role in ("lineup", "opponent"))
            # 按需组只复用请求前选定的那组，不因模型输出改变选择。
            for group in ((mode, "adaptive") if mode == adaptive else (mode,)):
                times[group].append(shared_ms + ms)
                row = stats[group]
                row["delivered"] += 1
                row["calls"] += calls
                row["verified_refs"] += len(citations[mode])
                row["background_refs"] += sum(r.background_ref is not None for r in result.reviews)
                row["disagree"] += result.status == "disagree"
                row["differs_from_A"] += any(r.option_id != prepared.options[0].id for r in result.reviews)
            if baseline is not None and baseline != (lineup, opponent):
                raise ValueError("相同角色脚本在单、双请求下交付不一致")
            baseline = lineup, opponent
        for mode in ("C", "C_equal", "B_equal"):
            stats[mode]["extra_refs_vs_B"] += len(citations[mode] - citations["B"])
    if not times["A"]:
        raise ValueError("没有双选题")
    for mode, elapsed in times.items():
        elapsed.sort()
        n = len(elapsed)
        stats[mode].update(samples=n, p50_ms=round(elapsed[ceil(.5 * n) - 1], 2),
                           p95_ms=round(elapsed[ceil(.95 * n) - 1], 2))
    return dict(audit=counts, groups=stats)


async def main():
    cache = dataset.RELEASE / dataset.ASSET
    dataset.check(cache)
    with closing(dataset.connect(cache)) as db:
        report = dict(transport="模拟模型，无真实 Token 和费用记录", dataset=dataset.VERSION,
                      annual=await compare(annual(db)), simulated=await compare(simulation(db)))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
