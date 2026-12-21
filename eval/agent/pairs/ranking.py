"""用固定小局独立比较本地双选，候选生成结束后才核对真实组合。"""

import argparse
import json
from contextlib import closing
from pathlib import Path
from time import perf_counter_ns

from bpmind.draft.decision import _cached, decision
from bpmind.draft.lanes import fitted_options, recommendation_gaps
from bpmind.draft.late import fill_history
from bpmind.draft.pair_review import prepare_review
from bpmind.history.advice import season_for
from bpmind.tools.preference import enabled
from eval.shared.estimates import delta, interval
from kpl_core import dataset
from kpl_core.competitions import EVALUATION_HOLDOUT
from kpl_core.rules import WINDOWS

from ..metrics.efficiency import percentile
from ..pair_review import LEAGUE_START, audit, draft_windows
from ..records import digest
from .stages import STARTS

TURNS = tuple(w[0] for w in WINDOWS if len(w) == 2)
SAMPLES = Path(__file__).with_name("double_samples.json")


def samples():
    """冻结原逐手抽样中的 90 个真实双选窗口，不按新版是否产生候选重新抽题。"""
    source = json.loads(SAMPLES.read_text())
    if source.keys() != LEAGUE_START.keys():
        raise ValueError("赛事清单不匹配")
    for league, turns in source.items():
        per_turn = 10 if league == EVALUATION_HOLDOUT else 5
        keys = {(game, int(turn)) for turn, games in turns.items() for game in games}
        if (set(map(int, turns)) != set(TURNS) or any(len(games) != per_turn for games in turns.values())
                or len({game for game, _ in keys}) != len(TURNS) * per_turn):
            raise ValueError("双选手次分布错误或小局重复")
        yield league, keys


def measure(request):
    """题面图鉴和滚动统计分开冻结。排除载入统计的时间，只计本地决策。"""
    ctx = request.context
    season_for(ctx.bp_reference)
    _cached.cache_clear()
    start = perf_counter_ns()
    plan = decision(ctx)
    elapsed = perf_counter_ns() - start
    prepared = prepare_review(request)
    audit(request, prepared)
    pairs = [sorted(o.hero_ids) for o in plan.options]
    if (len(pairs) > 3 or len({tuple(p) for p in pairs}) != len(pairs)
            or pairs != [sorted(o.hero_ids) for o in prepared.options]):
        raise ValueError("双选候选超额、重复或与评审不一致")
    return pairs, elapsed


def reachable(ctx, target):
    """只在评分时把候选池缩到历史两人，检查排序前是否已被过滤。"""
    ctx = fill_history(ctx)
    gaps = recommendation_gaps(ctx, ctx.side)
    if isinstance(gaps, str):
        return False
    heroes = [h for h in ctx.legal_heroes if h.id in target]
    if len(heroes) != 2:
        return False
    restricted = ctx.model_copy(update={"legal_heroes": heroes})
    return any(fitted_options(restricted, gaps))


def evaluate(game, request, *, fixed=False):
    turn = request.context.turn
    context = digest([dataset.SHA256, request.model_dump(mode="json"), request.context.lane_sample])
    pairs, elapsed = measure(request)
    target = sorted(game.turns[STARTS.index(turn)].heroes)
    if len(set(target)) != 2:
        raise ValueError("历史双选不完整")
    return dict(league=game.league, match=game.match, game=game.id, turn=turn, fixed=fixed,
                context=context, target=target, reachable=reachable(request.context, target),
                pairs=pairs, ns=elapsed)


def collect(db):
    rows = []
    for league, fixed in samples():
        seen = set()
        for game, windows in draft_windows(db, league):
            for turn in TURNS:
                key = (game.id, turn)
                if key not in fixed and league != EVALUATION_HOLDOUT:
                    continue
                if key in seen or turn not in windows:
                    raise ValueError("双选窗口重复或无法还原")
                seen.add(key)
                rows.append(evaluate(game, windows[turn], fixed=key in fixed))
        if not fixed <= seen:
            raise ValueError("缺少固定双选题")
    return rows


def summary(rows):
    n = len(rows)
    times = [r["ns"] / 1e6 for r in rows]
    first = sum(r["target"] in r["pairs"][:1] for r in rows)
    top = sum(r["target"] in r["pairs"] for r in rows)
    heroes = sum(len(set(r["target"]) & set().union(*r["pairs"])) for r in rows)
    return [n, sum(bool(r["pairs"]) for r in rows), sum(r["reachable"] for r in rows),
            first, top, f"{top/n:.2%}", f"{heroes}/{2*n}",
            *(f"{percentile(times, q):.2f}" for q in (.5, .95))]


def sections(rows):
    finals = [r for r in rows if r["league"] == EVALUATION_HOLDOUT]
    yield "五届固定", [r for r in rows if r["fixed"]]
    yield "年总固定", [r for r in finals if r["fixed"]]
    for league in LEAGUE_START:
        if league != EVALUATION_HOLDOUT:
            yield league, [r for r in rows if r["league"] == league]
    yield "年总全部", finals
    for turn in TURNS:
        yield f"年总第 {turn} 手", [r for r in finals if r["turn"] == turn]


def shared(pairs):
    return bool(set(pairs[0]).intersection(*pairs[1:]))


def diversity(rows):
    """只比较交付三组的窗口，另列分母。"""
    triples = [r["pairs"] for r in rows if len(r["pairs"]) == 3]
    if not triples:
        return [0, "—", "—"]
    distinct = sum(len(set().union(*pairs)) for pairs in triples)
    common = sum(shared(pairs) for pairs in triples)
    return [len(triples), f"{distinct / len(triples):.2f}", f"{common}/{len(triples)}"]


def identity(rows):
    return [(r["league"], r["match"], r["game"], r["turn"], r["fixed"], r["context"], r["target"])
            for r in rows]


def recall_change(current, baseline, k):
    """题面已配对。空方案按未命中，跨赛事的同名系列赛分开重抽。"""
    changes = []
    for new, old in zip(current, baseline, strict=True):
        target = new["target"]
        change = int(target in new["pairs"][:k]) - int(target in old["pairs"][:k])
        changes.append(((new["league"], new["match"]), change))
    gains = sum(x > 0 for _, x in changes)
    losses = sum(x < 0 for _, x in changes)
    return f"Recall@{k} 新增命中 {gains} 题、失去 {losses} 题，变化 {delta(interval(changes), points=True)}"


def late_overlap_change(current, baseline):
    changes = []
    for new, old in zip(current, baseline, strict=True):
        a, b = new["pairs"], old["pairs"]
        if new["turn"] == 18 and len(a) == len(b) == 3:
            changes.append(((new["league"], new["match"]), int(shared(a)) - int(shared(b))))
    return (f"第 18 手共用率差值只计两版都有三组的 {len(changes)} 题，"
            f"变化 {delta(interval(changes), points=True)}")


def report(current, baseline=None):
    if baseline is not None and identity(current) != identity(baseline):
        raise ValueError("前后局面、分路样本或历史动作不同，不能配对")
    lines = ["# 本地双选候选回放", "", f"题面摘要 `{digest(identity(current))[:16]}`。"
             "固定样本来自逐手题库，年总全部包含年总固定样本，同局三手相关。空方案保留在分母。", "",
             "| 范围 | 版本 | 题数 | 有候选 ↑ | 真实组合可入选 ↑ | 首组命中 ↑ | 前三命中 ↑ | 整组 Recall@3 ↑ | 英雄召回 ↑ | P50 ms ↓ | P95 ms ↓ |",
             "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    before = dict(sections(baseline)) if baseline is not None else {}
    spread = ["| 范围 | 版本 | 三组齐全 ↑ | 平均不同英雄数 ↑ | 三组共用同一英雄 ↓ |",
              "|---|---|---:|---:|---:|"]
    for label, rows in sections(current):
        for version, group in (("基线", before.get(label)), ("当前", rows)):
            if group is not None:
                lines.append("| " + " | ".join(map(str, [label, version, *summary(group)])) + " |")
                spread.append("| " + " | ".join(map(str, [label, version, *diversity(group)])) + " |")
    if baseline is not None:
        finals = [r for r in current if r["league"] == EVALUATION_HOLDOUT]
        original = [r for r in baseline if r["league"] == EVALUATION_HOLDOUT]
        series = len({r["match"] for r in finals})
        lines += ["", f"年总全部窗口按 {series} 场系列赛配对重抽 2,000 次，变化及 95% 区间以百分点计。", ""]
        for k in (1, 3):
            lines.append(f"- {recall_change(finals, original, k)}。")
        lines.append(f"- {late_overlap_change(finals, original)}。")
    return "\n".join([*lines, "", "整组不计顺序。可入选指通过图鉴、消耗、分路和形态限制，未要求进入前三。"
                      "英雄召回统计前三组并集覆盖的历史英雄数，每题分母为二。"
                      "仅计本地决策，不含载入赛季、构建评审证据和模型请求。", "",
                      "## 候选多样性", "", "只统计三组齐全的窗口。不同英雄数按三组并集计，最多六人。", "", *spread])


def run_cli(description, collect_rows, render):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--output", type=Path, help="新建逐题结果文件")
    parser.add_argument("--baseline", type=Path, help="对照同题旧结果")
    args = parser.parse_args()
    if not enabled():
        parser.error("请启用职业偏好")
    baseline = json.loads(args.baseline.read_text()) if args.baseline else None
    dataset.check(dataset.RELEASE / dataset.ASSET)
    with closing(dataset.connect(dataset.RELEASE / dataset.ASSET)) as db:
        rows = collect_rows(db)
    result = render(rows, baseline)
    if args.output:
        with args.output.open("x", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False)
    print(result)


if __name__ == "__main__":
    run_cli(__doc__, collect, report)
