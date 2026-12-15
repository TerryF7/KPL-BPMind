"""用可补位选项中的两两排序一致率评价截断名单。"""

import math
from collections import defaultdict
from statistics import fmean

from .options import finishers
from eval.bp.masking import masks
from eval.bp.preference import distributions, reference
from eval.datasets.cohorts import cohorts
from eval.recommendations.responses import key
from eval.shared.estimates import interval


def concordance(choices, hidden, order):
    """被遮英雄与每个替代者各比较一次。未列者全部并列末尾。"""
    if len(choices) < 2 or hidden not in choices or len(set(order)) != len(order):
        raise ValueError("比较需要多个候选、已知遮盖项和无重复名单")
    rank = {h: i for i, h in enumerate(order)}
    pos = rank.get(hidden, len(order))
    return fmean(0.5 if pos == rank.get(h, len(order)) else float(pos < rank.get(h, len(order)))
                 for h in choices if h != hidden)


def truncated(scores, hidden, limit):
    """同分者每个排列等可能，按隐藏英雄可能出现的名次求精确期望。"""
    n = len(scores)
    if limit < 1 or n < 2:
        raise ValueError("需要正的名单长度和至少两个候选")
    k = min(n, limit)
    tie = sum(math.isclose(value, scores[hidden], rel_tol=1e-12) for value in scores.values())
    ahead = sum(value > scores[hidden] and not math.isclose(value, scores[hidden], rel_tol=1e-12)
                for value in scores.values())
    return fmean((n - pos - 1 if pos < k else (n - k - 1) / 2) / (n - 1)
                 for pos in range(ahead, ahead + tie))


def comparators(q, counts, size):
    p = distributions(q.board, counts)
    return {k: truncated(p[k], q.hidden, size) for k in ("popularity", "allies")}


def indices(db, split):
    """按同阵容可见的四人做连接。外部请求不会收到被遮英雄或指标标签。"""
    matched = {}
    for batch in cohorts(db, split):
        counts = reference(db, batch)
        for sample in masks(db, batch):
            b = sample.board
            fingerprint = b.game.id, b.camp, frozenset(b.allies)
            if fingerprint in matched:
                raise ValueError("相同四名队友对应多个遮盖样本")
            matched[fingerprint] = sample, counts, batch.league
    return matched


def metrics(rows):
    names = ("popularity", "allies", "gain", "valid", "model", "over_popularity", "over_allies",
             "exposed", "list_fit", "fallback_gain")
    return {k: interval((r["match"], r.get(k)) for r in rows)
            for k in names if any(k in row for row in rows)}


def grouped(rows):
    return {"overall": metrics(rows), "by_league": {
        league: metrics([r for r in rows if r["league"] == league])
        for league in sorted({r["league"] for r in rows})
    }, "games": rows}


def baseline(index, size=3):
    by_game = defaultdict(list)
    for sample, counts, league in index.values():
        if sample.reason is None:
            g = sample.board.game
            by_game[g.id, g.match, league].append(comparators(sample, counts, size))
    rows = []
    for (gid, match, league), values in by_game.items():
        a, b = (fmean(v[k] for v in values) for k in ("popularity", "allies"))
        rows.append({"game": gid, "match": match, "league": league, "slots": len(values),
                     "popularity": a, "allies": b, "gain": b - a})
    return grouped(rows)


def evaluate_choice(q, counts, reply):
    valid = reply.status == "ok"
    row = {"valid": int(valid), "fallback_gain": 0.0}
    if not valid:
        return row
    scores = comparators(q, counts, len(reply.ids))
    pool = q.board.choices
    value = concordance(pool, q.hidden, reply.ids)
    overlap = sum(h in pool for h in reply.ids)
    ties = 0 if q.hidden in reply.ids else len(pool) - overlap - 1
    return {
        **row, **scores, "model": value, "over_popularity": value - scores["popularity"],
        "over_allies": value - scores["allies"], "exposed": 1 - ties / (len(pool) - 1),
        "list_fit": overlap / len(reply.ids), "fallback_gain": value - scores["allies"],
    }


def original(index, case):
    allies = frozenset(a.hero_id for a in case.context.history if a.kind == "pick" and a.side == "red")
    sample, counts, _ = index[case.game.id, 1, allies]
    if not sample.reason and set(sample.board.choices) != finishers(case.context):
        raise ValueError("遮盖池与末选题的可补位英雄不一致")
    return sample, counts


def recorded(index, tasks, replies):
    variants = defaultdict(list)
    for task in tasks:
        if task.label == "switch":
            continue
        c = task.case
        q, counts = original(index, c)
        if q.reason:
            continue
        stats = evaluate_choice(q, counts, replies[key(task)])
        variants[task.label].append({"game": c.game.id, "match": c.game.match, "league": c.league, **stats})
    return {label: grouped(rows) for label, rows in variants.items()}
