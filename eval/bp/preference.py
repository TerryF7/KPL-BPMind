"""计入每一个阵容位置，参考期未见的选择合并为独立类别。"""

import math
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from statistics import fmean

from .masking import positions
from .structure import lane_reference, states
from eval.datasets.cohorts import cohorts
from eval.datasets.records import appearances, reviewed
from eval.shared.estimates import interval

OTHER = "__unseen__"
METHODS = ("popularity", "raw_allies", "lanes", "partners")


@dataclass(frozen=True)
class Counts:
    seen: Counter
    together: Counter


def reference(db, batch, *, include=None):
    """以阵营分组读十人阵容。留一校准只在参考期内排除整场系列赛。"""
    records = []
    for game in batch.reference:
        if include is not None and game.match not in include:
            continue
        rows = appearances(db, game.id)
        if len(rows) != 10 or [a[0] for a in rows] != [1] * 5 + [2] * 5:
            raise ValueError("参考期阵容缺失")
        records.append([a[1] for a in rows])
    return from_games(records)


def from_games(games):
    counts = Counts(Counter(), Counter())
    for game in games:
        counts.seen.update(game)
        for side in (game[:5], game[5:]):
            counts.together.update((a, b) for a in side for b in side if a != b)
    return counts


def distributions(board, counts):
    # 先给每个可行候选一次平滑。每名队友额外提供一个条件分布，
    # 没有搭档记录时该分布完全退回热度。用算术平均避免重复相乘。
    ids = board.choices

    def frequency(histogram):
        denom = sum(histogram[h] + 1 for h in ids)
        return {h: (histogram[h] + 1) / denom for h in ids}

    base = frequency(counts.seen)
    weighted = base.copy()
    for ally in board.allies:
        hits = {h: counts.together[ally, h] for h in ids}
        total = sum(hits.values()) + 1
        for h in ids:
            weighted[h] += (hits[h] + base[h]) / total
    return {"popularity": base,
            "allies": {h: weighted[h] / (len(board.allies) + 1) for h in ids}}


def fit_mass(db, batch):
    """只在参考期内逐场留出，用其余系列赛估计有可行池时的入池概率。"""
    matches = {g.match for g in batch.reference}
    if len(matches) < 2:
        raise ValueError("估计入池概率至少需要两场参考系列赛")
    inside = total = absent = unknown_in_tail = unknown_absent = 0
    excluded = {}
    for mid in sorted(matches):
        lanes, _ = lane_reference(db, batch, include=matches - {mid})
        known = reference(db, batch, include=matches - {mid}).seen
        held = tuple(g for g in batch.reference if g.match == mid)
        usable = []
        for game, draft, used, issue in reviewed(db, held):
            if issue:
                excluded[game.id] = issue
            else:
                usable.append((game, draft, used))
        for board, hidden, *_ in positions(usable, lanes):
            if board.choices:
                inside += int(hidden in board.choices)
                total += 1
                unknown_in_tail += int(hidden not in known)
            else:
                absent += 1
                unknown_absent += int(hidden not in known)
    if not total + absent:
        raise ValueError("没有可用于校准的完整参考局")
    # 池外再区分已知但无适配分路的英雄与从未见过的英雄。
    overall = (unknown_in_tail + unknown_absent + 0.5) / (total + absent + 1)
    return {"inside": inside, "total": total, "excluded": excluded, "mass": (inside + 0.5) / (total + 1),
            "absent": absent, "unknown_in_tail": unknown_in_tail, "unknown_absent": unknown_absent,
            "other": overall, "other_given_outside": (unknown_in_tail + 0.5) / (total - inside + 1),
            "other_given_absent": (unknown_absent + 0.5) / (absent + 1) if absent else overall}


def allocate(weights, other):
    """未见项不参与已知选项的加一平滑。已知选项为空时全部归到未见项。"""
    if not 0 < other < 1 or OTHER in weights:
        raise ValueError("未见项需要独立且有效的概率")
    total = math.fsum(weights.values())
    if not weights:
        return {OTHER: 1.0}
    return {**{h: v / total * (1 - other) for h, v in weights.items()}, OTHER: other}


def predict(board, blocked, counts, fit):
    """不传被遮项。分路无解时按所有已知英雄的热度和该情形的未见比例分配。"""
    mass = fit["mass"]
    if not 0 < mass < 1 or OTHER in counts.seen:
        raise ValueError("无效的入池概率或未见类别")
    ids = tuple(sorted(set(counts.seen) - set(blocked), key=int))
    if not set(board.choices) <= set(ids):
        raise ValueError("分路池包含不可用或未出现的英雄")
    if not ids:
        return {name: {OTHER: 1.0} for name in METHODS}
    broad = distributions(replace(board, choices=ids), counts)
    base = broad["popularity"]
    result = {"popularity": allocate(base, fit["other"]),
              "raw_allies": allocate(broad["allies"], fit["other"])}
    if not board.choices:
        fallback = allocate(base, fit["other_given_absent"])
        return {**result, "lanes": fallback, "partners": fallback}
    restricted = distributions(board, counts)
    outside = {h: base[h] for h in ids if h not in board.choices}
    distribution = allocate(outside, fit["other_given_outside"])
    tail = {h: value * (1 - mass) for h, value in distribution.items()}
    for label, key in (("lanes", "popularity"), ("partners", "allies")):
        result[label] = {**tail, **{h: value * mass for h, value in restricted[key].items()}}
    return result


def score(predictions, hidden, known):
    label = hidden if hidden in known else OTHER
    row = {"other": int(label == OTHER)}
    for name in METHODS:
        p = predictions[name]
        if label not in p or not math.isclose(math.fsum(p.values()), 1.0) or min(p.values()) <= 0:
            raise ValueError("目标或概率分布异常，禁止静默丢题")
        row[name + "_other"] = p[OTHER]
        row[name + "_novelty_brier"] = (p[OTHER] - row["other"]) ** 2
        row[name] = -math.log(p[label])
        row[name + "_brier"] = 1 - 2 * p[label] + math.fsum(v * v for v in p.values())
    for suffix in ("", "_brier"):
        for label, before, after in (("lane_gain", "popularity", "lanes"), ("pair_gain", "lanes", "partners"),
                                     ("vs_raw", "raw_allies", "partners")):
            row[label + suffix] = row[before + suffix] - row[after + suffix]
    return row


def summary(rows):
    keys = (*METHODS, "lane_gain", "pair_gain", "vs_raw")
    return {"games": len(rows), **{k: sum(r[k] for r in rows) for k in ("slots", "other", "pool", "inside")},
            **{k + end: interval((r["match"], r[k + end]) for r in rows)
               for k in METHODS for end in ("_other", "_novelty_brier")},
            **{k + end: interval((r["match"], r[k + end]) for r in rows)
               for k in keys for end in ("", "_brier")}}


def evaluate(db, split):
    rows, calibration = [], {}
    for b in cohorts(db, split):
        fit = fit_mass(db, b)
        calibration[b.key] = fit
        lanes, _ = lane_reference(db, b)
        counts = reference(db, b)
        per_game = defaultdict(list)
        for board, hidden, blocked, _ in positions(states(db, b), lanes):
            forecasts = predict(board, blocked, counts, fit)
            item = score(forecasts, hidden, counts.seen)
            item.update(pool=int(bool(board.choices)), inside=int(hidden in board.choices))
            per_game[board.game.id].append(item)
        for g in b.target:
            values = per_game[g.id]
            if len(values) != 10:
                raise ValueError("每局需完整核算双方十个位置")
            row = {"window": b.key, "game": g.id, "match": g.match, "league": b.league, "group": g.group,
                   "number": g.number, "slots": 10}
            for key in values[0]:
                aggregate = sum if key in ("pool", "inside", "other") else fmean
                row[key] = aggregate(v[key] for v in values)
            rows.append(row)
    return {"split": split, "calibration": calibration, "overall": summary(rows),
            **{"by_" + key: {k: summary([r for r in rows if r[key] == k]) for k in sorted({r[key] for r in rows})}
               for key in ("league", "group")}, "games": rows}
