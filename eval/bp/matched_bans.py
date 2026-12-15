"""同日同英雄、同局号、同阵营，双向匹配实际 Ban，控制英雄固有热度。"""

from collections import defaultdict
from dataclasses import dataclass
from statistics import fmean

from . import ban_set, paired_series
from eval.bp.structure import states
from eval.datasets import audit
from eval.datasets.cohorts import cohorts
from eval.shared.estimates import interval


@dataclass(frozen=True)
class Opening:
    spent: frozenset
    frequency: dict
    depletion: dict
    actual: frozenset


def compare(a, b):
    """同一对比赛中两个方向都须有可比英雄。先按方向平均，抵消场间固定差值。"""
    if a.frequency.keys() != a.depletion.keys() or b.frequency.keys() != b.depletion.keys():
        raise ValueError("禁用基线与消耗模型的开局英雄池不符")
    common = a.frequency.keys() & b.frequency.keys()
    sides = [sorted(common & (x.spent - y.spent)) for x, y in ((a, b), (b, a))]
    if not all(sides):
        return None
    metrics = defaultdict(list)
    for x, y, heroes in ((a, b, sides[0]), (b, a, sides[1])):
        metrics["exclusive"].append(fmean(h in x.actual for h in heroes))
        metrics["shared"].append(fmean(h in y.actual for h in heroes))
        for field in ("frequency", "depletion"):
            left, right = getattr(x, field), getattr(y, field)
            metrics[field].append(fmean(left[h]-right[h] for h in heroes))
    values = {k: fmean(v) for k, v in metrics.items()}
    gap = values["exclusive"] - values["shared"]
    return {**values, "heroes": sum(map(len, sides)), "gap": gap,
            "above_frequency": gap-values["frequency"], "above_depletion": gap-values["depletion"]}


def summary(rows):
    by_pair = defaultdict(list)
    for r in rows:
        by_pair[r["source"]].append(r)
    result = {"sides": len(rows), "pairs": len(by_pair), "heroes": sum(r["heroes"] for r in rows)}
    for k in ("exclusive", "shared", "gap", "frequency", "depletion", "above_frequency", "above_depletion"):
        units = [(mid, fmean(r[k] for r in group)) for mid, group in by_pair.items()]
        result[k] = interval(units)
        if k == "gap":
            result["positive"] = sum(v > 0 for _, v in units)
            result["negative"] = sum(v < 0 for _, v in units)
            alt = interval((by_pair[mid][0]["window"], score) for mid, score in units)
            alt["windows"] = alt.pop("series")
            result["gap_windows"] = alt
    return result


def evaluate(db, split):
    batches = cohorts(db, split)
    audit.verify_evidence(db, batches)
    pairs, sample, _ = paired_series.plan(batches)
    eligible = pairs.keys() | set(pairs.values())
    openings, rows = defaultdict(dict), []
    for b in batches:
        base, beta = ban_set.fit(db, b)
        for g, played, used in states(db, b):
            if g.match not in eligible or g.number == 1:
                continue
            for camp in (0, 1):
                p = ban_set.predict(base[camp], used[1-camp], used[camp], beta)
                openings[g.match][g.number, camp] = Opening(
                    used[camp], p["frequency"].inclusion, p["depletion"].inclusion, frozenset(played.bans[camp]))
    missing = 0
    for pair in sample:
        a, b = openings[pair["source"]], openings[pair["review"]]
        for key in sorted(a.keys() & b.keys()):
            value = compare(a[key], b[key])
            if value is None:
                missing += 1
                continue
            rows.append({**pair, "number": key[0], "camp": key[1], **value})
    return {"split": split, "scheduled_pairs": len(sample), "missing_direction": missing, "overall": summary(rows),
            "same_group": summary([r for r in rows if r["group"] == r["review_group"]]), "sides": rows}
