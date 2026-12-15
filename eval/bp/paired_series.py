"""每个比赛日最多用一场出题、另一场事后复核，不让两场互相打分。"""

from collections import defaultdict
from datetime import datetime
from itertools import combinations
from statistics import fmean

from eval.shared.estimates import interval


def plan(batches):
    """只看首局赛程、分组和参赛队，不按胜负、系列赛长度或可评题数选取。"""
    days, overlaps = defaultdict(list), set()
    for b in batches:
        overlaps.update(b.overlaps)
        for g in b.target:
            if g.number == 1:
                days[b.key, g.start[:10]].append(g)
    pairs, rows = {}, []
    for (key, day), games in sorted(days.items()):
        options = []
        for a, b in combinations(sorted(games, key=lambda g: (g.start, g.match)), 2):
            if a.start == b.start or (a.match, b.match) in overlaps or {a.blue, a.red} & {b.blue, b.red}:
                continue
            gap = datetime.fromisoformat(b.start) - datetime.fromisoformat(a.start)
            options.append(((a.group != b.group, gap, a.start, a.match, b.match), a, b))
        if not options:
            continue
        _, first, later = min(options, key=lambda x: x[0])
        if {first.match, later.match} & (pairs.keys() | set(pairs.values())):
            raise ValueError("同一系列赛重复出题或复核")
        pairs[first.match] = later.match
        rows.append({"window": key, "day": day, "source": first.match, "review": later.match,
                     "group": first.group, "review_group": later.group})
    return pairs, rows, len(days) - len(pairs)


def by_pair(rows, field, sample):
    """先同一局各位置平均，再同一出题场各局平均。每对系列赛等权。"""
    games = defaultdict(list)
    for r in rows:
        if r.get(field) is not None:
            games[r["match"], r["game"]].append(r[field])
    matches = defaultdict(list)
    for (mid, _), values in games.items():
        matches[mid].append(fmean(values))
    units = {mid: fmean(values) for mid, values in matches.items()}
    index = {s["source"]: s for s in sample}
    if not units.keys() <= index.keys():
        raise ValueError("存在未事先配对的出题场")
    windows = interval((index[mid]["window"], x) for mid, x in units.items())
    windows["windows"] = windows.pop("series")
    sensitivity = [fmean(v for other, v in units.items() if other != mid) for mid in units if len(units) > 1]
    return {"games": len(games), "pairs": len(units), "positive": sum(v > 0 for v in units.values()),
            "negative": sum(v < 0 for v in units.values()), "effect": interval(units.items()),
            "windows": windows, "leave_one_out": [min(sensitivity), max(sensitivity)] if sensitivity else None,
            "by_pair": units}
