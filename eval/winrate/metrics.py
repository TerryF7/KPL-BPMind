"""只在相同目标局上配对比较。以系列赛为单位同步重抽，另按届等权复核。"""

import csv
import gzip
import json
from collections import defaultdict
from io import TextIOWrapper

import numpy as np
from scipy.special import expit
from scipy.stats import rankdata

from analytics.models.calibration import logits

from ..shared.bootstrap import paired_bands
from ..shared.files import dump, write_csv
from .records import read
from .select import GATE, calibration

BASELINES = {
    "elo": "even", "bt": "even", "glicko": "elo", "fast": "bt", "medium": "bt",
    "slow": "bt", "dynamic": "bt", "tiers": "dynamic", "lineup": "dynamic",
    "players": "dynamic", "map": "players", "hierarchy": "players",
    "broad": "players", "hero": "players", "priority": "players",
    "broad_mastery": "broad", "broad_pairs": "broad_mastery", "broad_latent": "broad_mastery",
    "mastery": "hero", "pairs": "mastery", "latent": "mastery",
    "pre": "bt", "post": "pre",
}
KEYS = ("protocol", "split", "window", "league", "match", "game", "day", "group",
        "field", "new_five", "number", "outcome")


def auc(y, p):
    pos = y.sum()
    if pos == 0 or pos == len(y):
        return None
    return float((rankdata(p)[y == 1].sum() - pos*(pos+1)/2) / (pos*(len(y)-pos)))


def loss(y, p):
    z = logits(p)
    return np.logaddexp(0., z) - y*z


def calibration_bins(y, p, bins=10):
    bins_used = np.minimum((p*bins).astype(int), bins-1)
    for i in range(bins):
        mask = bins_used == i
        if mask.any():
            yield dict(lower=i/bins, upper=(i+1)/bins, games=int(mask.sum()),
                       prediction=float(p[mask].mean()), observed=float(y[mask].mean()))


def ece(y, p, bins=5):
    return sum(b["games"] * abs(b["prediction"]-b["observed"])
               for b in calibration_bins(y, p, bins)) / len(y)


def compared(rows, pairs, draws):
    league, idx = np.unique([r["league"] for r in rows], return_inverse=True)
    y = np.array([r["outcome"] for r in rows])
    matches = [r["match"] for r in rows]
    if len({r["game"] for r in rows}) != len(rows):
        raise ValueError("同一时间方案中目标小局重复")
    names = set().union(*pairs)
    p = {k: np.array([r[k] for r in rows]) for k in names}
    log = {k: loss(y, a) for k, a in p.items()}
    sq = {k: (a-y)**2 for k, a in p.items()}
    diff = np.column_stack([m[k]-m[b] for k, b in pairs for m in (log, sq)])
    intervals = paired_bands(matches, diff, draws)
    for i, (name, base) in enumerate(pairs):
        de = np.bincount(idx, weights=diff[:, 2*i]) / np.bincount(idx)
        yield dict(model=name, base=base, games=len(rows), series=len(set(matches)),
                   events=len(league), wins=int(np.sum(de < 0)), macro_delta=float(de.mean()),
                   loss=float(log[name].mean()), base_loss=float(log[base].mean()),
                   delta=float(diff[:, 2*i].mean()), low=intervals[2*i][0], high=intervals[2*i][1],
                   brier=float(sq[name].mean()), base_brier=float(sq[base].mean()),
                   delta_brier=float(diff[:, 2*i+1].mean()),
                   brier_low=intervals[2*i+1][0], brier_high=intervals[2*i+1][1],
                   ece5=ece(y, p[name]), ece10=ece(y, p[name], 10), auc=auc(y, p[name]),
                   accuracy=float(np.mean((p[name] > .5) == y)))


def attach_scores(batch, locked):
    groups = defaultdict(list)
    earlier = {}
    with gzip.GzipFile(batch / "predictions.csv.gz", "xb", mtime=0) as z, TextIOWrapper(
            z, encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=[*KEYS, "pre", "post", "change"])
        writer.writeheader()
        for record in read(batch / "evaluation.csv.gz"):
            protocol = record["protocol"]
            cal = calibration(locked, protocol)
            record["pre"] = float(expit(cal.pre(record["players"])))
            record["post"] = float(expit(cal.post(record)))
            record["change"] = record["post"] - record["pre"]
            if protocol == "history":
                if any(v for k, v in cal.effects.items() if k not in {"priority", "broad", "hero"}):
                    raise ValueError("无队名对照不能使用选手或队伍信息")
                record["neutral"] = float(expit(cal.post(record)-cal.pre(record["players"])))
            groups[protocol, record["split"]].append(record)
            writer.writerow({k: record[k] for k in writer.fieldnames})
            if protocol == "recent":
                earlier[record["game"]] = record
    matches = set()
    for (protocol, _), rows in groups.items():
        if protocol != "history":
            continue
        for r in rows:
            other = earlier[r["game"]]
            if any(r[k] != other[k] for k in ("match", "day", "split", "outcome")):
                raise ValueError("长短窗口的目标未对齐")
            matches.add(r["game"])
            for key in ("bt", "elo", "pre", "post"):
                r["recent_"+key] = other[key]
    if set(earlier) != matches:
        raise ValueError("长短窗口的样本数不同")
    return groups


def slices(rows):
    out = defaultdict(list)
    for row in rows:
        for field in ("league", "field", "group", "new_five"):
            out[field, row[field]].append(row)
    return out


def decision(rows, model, base, gate):
    def find(split):
        return next(r for r in rows if r["protocol"] == gate["protocol"] and r["split"] == split
                    and r["model"] == model and r["base"] == base)

    check, annual = find(gate["split"]), find("finals")
    criteria = {
        "events": check["events"] >= gate["minimum_events"],
        "interval": check["high"] is not None and check["high"] < 0,
        "brier": check["delta_brier"] < 0,
        "average_event": check["macro_delta"] < 0,
        "majority_events": check["wins"]*2 > check["events"],
        "calibration": check["ece5"] <= gate["max_ece5"],
        "annual_log_loss": annual["delta"] <= 0,
        "annual_brier": annual["delta_brier"] <= 0,
    }
    return dict(model=model, base=base, passed=all(criteria.values()), checks=criteria)


def summarize(batch, draws):
    locked = json.loads((batch / "lock.json").read_text())
    if locked["gate"] != GATE:
        raise ValueError("验收标准与锁定记录不同")
    groups = attach_scores(batch, locked)
    results, subs, bins, dev = [], [], [], []
    development = defaultdict(list)
    for r in read(batch / "development.csv.gz"):
        development[r["protocol"]].append(r)
    raw = [(k, v) for k, v in BASELINES.items() if k not in {"pre", "post"}]
    for protocol, rows in development.items():
        dev.extend(dict(protocol=protocol, **r) for r in compared(rows, raw, 0))
    for (protocol, split), rows in groups.items():
        keys = dict(protocol=protocol, split=split)
        pairs = [*BASELINES.items(), ("pre", "players"), ("pre", "elo"), ("dynamic", "elo"),
                 ("post", "bt"), ("post", "priority")]
        small = [("players", "dynamic"), ("tiers", "dynamic"), ("pre", "bt"), ("post", "pre")]
        if protocol == "history":
            pairs += [("pre", "recent_bt"), ("pre", "recent_elo"), ("pre", "recent_pre"),
                      ("post", "recent_post"), ("bt", "recent_bt"), ("neutral", "even")]
            small += [("pre", "recent_bt")]
        results.extend(dict(**keys, **r) for r in compared(rows, pairs, draws))
        for (dimension, value), subset in slices(rows).items():
            subs.extend(dict(**keys, dimension=dimension, value=value, **r)
                        for r in compared(subset, small, 0))
        for k in ("bt", "elo", "players", "pre", "post"):
            y = np.array([r["outcome"] for r in rows])
            p = np.array([r[k] for r in rows])
            bins.extend(dict(**keys, model=k, **r) for r in calibration_bins(y, p))
    write_csv(batch / "dev_metrics.csv", dev)
    write_csv(batch / "metrics.csv", results)
    write_csv(batch / "slices.csv", subs)
    write_csv(batch / "calibration.csv", bins)
    decisions = dict(draws=draws, pre=decision(results, "pre", "recent_bt", locked["gate"]),
                     post=decision(results, "post", "pre", locked["gate"]))
    dump(batch / "gates.json", decisions)
    return decisions
