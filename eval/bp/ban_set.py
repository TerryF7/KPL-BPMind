"""基于开局消耗预测整组禁用英雄，只从参考期学习单方可选的影响。"""

import math
from collections import Counter
from dataclasses import dataclass

from eval.bp.structure import states
from eval.datasets import audit
from eval.datasets.cohorts import cohorts
from eval.datasets.records import reviewed, verify_public
from eval.shared.estimates import interval

ARMS = ("uniform", "frequency", "depletion")


@dataclass(frozen=True)
class Forecast:
    weights: dict
    normalizer: float
    inclusion: dict


def distribution(weights, k=5):
    """每个 k 元集合的概率与元素权重乘积成正比。前后缀多项式只保留 0 至 k 次项。"""
    if not 1 <= k <= len(weights) or not all(math.isfinite(x) and x > 0 for x in weights.values()):
        raise ValueError("候选数或集合权重无效")

    def extend(row, weight):
        return [1.0] + [row[j] + weight * row[j-1] for j in range(1, k+1)]

    items = list(weights.items())
    prefix = [[1.0] + [0.0]*k]
    for _, w in items:
        prefix.append(extend(prefix[-1], w))
    total = prefix[-1][k]
    suffix, probs = prefix[0], {}
    for i in reversed(range(len(items))):
        h, w = items[i]
        other = math.fsum(prefix[i][j]*suffix[k-1-j] for j in range(k))
        probs[h] = w * other / total
        suffix = extend(suffix, w)
    if not math.isclose(math.fsum(probs.values()), k) or max(probs.values()) > 1 + 1e-12:
        raise ValueError("集合包含概率之和或范围不符")
    return Forecast(weights, total, probs)


def loss(forecast, observed):
    if len(observed) != 5 or len(set(observed)) != 5:
        raise ValueError("需要五名不同的禁用英雄")
    probs = forecast.inclusion
    # 未见英雄的预测概率是零，仍为每名未见者计一次完整的平方误差。
    brier = (math.fsum(p*p for p in probs.values()) + 5 - 2*math.fsum(probs.get(h, 0) for h in observed)) / 5
    log_loss = None
    if set(observed) <= probs.keys():
        log_loss = math.log(forecast.normalizer) - math.fsum(math.log(forecast.weights[h]) for h in observed)
    return brier, log_loss


def reference(rows):
    heroes = sorted({h for _, p, _ in rows for side in p.bans+p.picks for h in side}, key=int)
    result = []
    for camp in (0, 1):
        selected = Counter(h for _, p, _ in rows for h in p.bans[camp])
        possible = Counter(h for _, _, u in rows for h in heroes if h not in u[1-camp])
        result.append({h: (1 + selected[h]) / (1 + possible[h] - selected[h]) for h in heroes})
    return result


def mass(weights, spent, k):
    """按五个位置中有几个只有对手能选来分组。两类权重各自求对称多项式。"""
    left, right = [1.0] + [0.0]*k, [1.0] + [0.0]*k
    for h, w in weights.items():
        poly = left if h in spent else right
        for i in range(k, 0, -1):
            poly[i] += w * poly[i-1]
    return [left[i]*right[k-i] for i in range(k+1)]


def expected(masses, beta):
    """未归一化质量乘 exp(β×个数)，先减去最大的指数。"""
    shift = max(i*beta for i, m in enumerate(masses) if m > 0)
    terms = [m*math.exp(i*beta-shift) if m else 0 for i, m in enumerate(masses)]
    return math.fsum(i*t for i, t in enumerate(terms)) / math.fsum(terms)


def estimate(samples):
    """单位正态先验下的正则化极大似然。一阶导数严格递减，二分求唯一零点。"""
    if not samples:
        return 0.0
    observed = sum(count for _, count in samples)
    high = sum(len(masses)-1 for masses, _ in samples)
    low = -high
    for _ in range(56):
        beta = (low + high) / 2
        slope = observed - math.fsum(expected(masses, beta) for masses, _ in samples) - beta
        if slope > 0:
            low = beta
        elif slope < 0:
            high = beta
        else:
            return beta
    return (low + high) / 2


def fit(db, batch):
    verify_public(db, batch)
    rows = [(g, played, used) for g, played, used, issue in reviewed(db, batch.reference) if not issue]
    samples = []
    for match in sorted({g.match for g, _, _ in rows}):
        base = reference([r for r in rows if r[0].match != match])
        for g, p, used in rows:
            if g.match != match or g.number == 1:
                continue
            for side in (0, 1):
                active = {h: w for h, w in base[side].items() if h not in used[1-side]}
                # 只在参考折内拟合时按有支持的标签数条件化，正式预测始终五名。
                seen = active.keys() & set(p.bans[side])
                if seen:
                    samples.append((mass(active, used[side], len(seen)), len(seen & used[side])))
    return reference(rows), estimate(samples)


def predict(weights, unavailable, spent, beta):
    active = {h: w for h, w in weights.items() if h not in unavailable}
    multiplier = math.exp(beta)
    return {
        "uniform": distribution(dict.fromkeys(active, 1.0)),
        "frequency": distribution(active),
        "depletion": distribution({h: w * multiplier if h in spent else w for h, w in active.items()}),
    }


def examples(db, batch, base, beta):
    for g, played, used in states(db, batch):
        if g.number > 1:
            for side in (0, 1):
                forecast = predict(base[side], used[1-side], used[side], beta)
                yield g, side, forecast, played.bans[side]


def summary(rows):
    result = {"sides": len(rows), "games": len({r["game"] for r in rows}),
              "missed": sum(r["missed"] for r in rows)}
    for metric in ("brier", "log_loss"):
        data = {}
        for arm in ARMS:
            data[arm] = interval((r["match"], r[arm][metric]) for r in rows)
        pairs = [(r["match"], r["window"], r["frequency"][metric] - r["depletion"][metric]) for r in rows
                 if r["depletion"][metric] is not None]
        data["gain"] = interval((mid, change) for mid, _, change in pairs)
        by_window = interval((w, change) for _, w, change in pairs)
        by_window["windows"] = by_window.pop("series")
        data["gain_windows"] = by_window
        result[metric] = data
    return result


def evaluate(db, split):
    batches = cohorts(db, split)
    audit.verify_evidence(db, batches)
    rows, effects = [], {}
    for b in batches:
        base, beta = fit(db, b)
        effects[b.key] = math.exp(beta)
        for g, camp, forecast, actual in examples(db, b, base, beta):
            row = {"game": g.id, "match": g.match, "number": g.number, "camp": camp, "window": b.key,
                   "group": g.group, "league": b.league, "missed": len(set(actual)-forecast["frequency"].weights.keys())}
            for name, law in forecast.items():
                score, nll = loss(law, actual)
                row[name] = {"brier": score, "log_loss": nll}
            rows.append(row)
    return {"split": split, "weights": effects, "overall": summary(rows),
            **{"by_"+key: {v: summary([r for r in rows if r[key] == v]) for v in sorted({r[key] for r in rows})}
               for key in ("league", "group", "number")}, "sides": rows}
