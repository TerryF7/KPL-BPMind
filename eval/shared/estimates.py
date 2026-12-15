"""以系列赛为抽样单位。序列内先聚合，重复、换边和同局的对照不扩大分母。"""

import random
from collections import defaultdict
from statistics import fmean, quantiles


def mean(values):
    return fmean(values) if values else None


def interval(observations, draws=2000):
    """传入 (系列赛 ID, 数值) 元组。配对比较先在同一局面求差。"""
    clusters = defaultdict(list)
    for match, value in observations:
        if value is not None:
            clusters[match].append(value)
    units = [(sum(xs), len(xs)) for _, xs in sorted(clusters.items())]
    result = {"n": sum(n for _, n in units), "series": len(units), "mean": None, "ci95": None}
    if units:
        result["mean"] = sum(total for total, _ in units) / result["n"]
    if len(units) > 1:
        rng = random.Random(20261212)
        values = []
        for _ in range(draws):
            sample = rng.choices(units, k=len(units))
            values.append(sum(x for x, _ in sample) / sum(n for _, n in sample))
        cuts = quantiles(values, n=1000, method="inclusive")
        result["ci95"] = [cuts[24], cuts[974]]
    return result


def pct(value):
    return "—" if value is None else f"{value:.2%}"


def fraction(result):
    if not result["n"]:
        return "—"
    return f'{round(result["mean"]*result["n"])}/{result["n"]}'


def estimate(stats, field):
    data = stats[field]
    if data["mean"] is None:
        return "—"
    return f'{pct(data["mean"])}（{data["n"]} 局）'


def value(stats, field, digits=3):
    x = stats[field]["mean"]
    return "—" if x is None else f"{x:.{digits}f}"


def delta(stats, *, digits=3, points=False):
    """同一局面先求差，再对系列赛或独立场对重抽。"""
    if stats["mean"] is None:
        return "—"

    def signed(x):
        x = round(100 * x, 2) if points else round(x, digits)
        places = 2 if points else digits
        return f"{x:+.{places}f}" if x else f"{0:.{places}f}"

    bounds = stats["ci95"]
    return signed(stats["mean"]) + (" [" + ", ".join(map(signed, bounds)) + "]" if bounds else "")
