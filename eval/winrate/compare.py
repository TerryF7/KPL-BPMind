"""同一批目标逐局配对，分开报告校准、首发熟练度对照和工作台输入。"""

import argparse
import json
from collections import defaultdict
from pathlib import Path

from scipy.special import expit

from analytics.models.calibration import Calibration
from kpl_core.dataset import digest

from ..shared.files import csv_rows, dump, write_csv
from . import DEFAULT
from .metrics import compared
from .records import read
from .select import calibration
from .turn_metrics import MILESTONES
from .verify import verify_manifest


def indexed(rows):
    result = {}
    for row in rows:
        if row["game"] in result:
            raise ValueError("重复小局")
        result[row["game"]] = row
    return result


def history(batch, stem):
    return indexed(r for r in read(batch / (stem + ".csv.gz")) if r["protocol"] == "history")


def pair(old, new):
    if old.keys() != new.keys():
        raise ValueError("目标小局未对齐")
    for key, a in old.items():
        b = new[key]
        if any(a[k] != b[k] for k in ("split", "league", "window", "day", "match", "outcome")):
            raise ValueError(f"{key} 的时间窗或标签不同")
        yield a, b


def web_score(row, cal):
    delta = sum(w * float(row[k]) for k, w in cal.effects.items())
    return float(expit(cal.pre(float(row["pre"])) + delta))


def forecasts(old, new, daily):
    locks = [json.loads((p/"lock.json").read_text()) for p in (old, new)]
    models = [calibration(lock, "history") for lock in locks]
    if any(lock["methods"]["history"]["recipe"] != "mix" for lock in locks):
        raise ValueError("加入 2019 年的对照要求两批均为 history/mix")
    alternate = locks[1]["methods"]["history"]["lineup_only"]
    challenger = Calibration(**alternate["calibration"])
    web = indexed(csv_rows(daily))
    before, after = (history(p, "predictions") for p in (old, new))
    raw = history(new, "evaluation")
    if raw.keys() != web.keys() or web.keys() != after.keys():
        raise ValueError("未指定首发的匹配样本不完整")
    for a, b in pair(before, after):
        key = a["game"]
        d = web[key]
        if not d["through"] < d["day"] == b["day"]:
            raise ValueError("工作台历史超出截止日")
        yield dict(game=key, league=b["league"], match=b["match"], split=b["split"],
                   outcome=b["outcome"], paired=int(d["paired"]),
                   old_pre=a["pre"], pre=b["pre"], old_post=a["post"], post=b["post"],
                   lineup=float(expit(challenger.post(raw[key]))),
                   old_web=web_score(d, models[0]), web=web_score(d, models[1]))


def development(old, new, draws):
    # 避免用事后拟合的校准参数回测参与训练的赛季。
    a, b = (history(p, "development") for p in (old, new))
    early = [r for r in b.values() if r["league"].startswith("2019")]
    result, = compared(early, [("players", "even")], draws)
    yield dict(split="2019", **result)
    linked = []
    for left, right in pair(a, {k: r for k, r in b.items() if not r["league"].startswith("2019")}):
        if right["league"].startswith("2020"):
            linked.append(dict(right, prior=left["players"]))
    result, = compared(linked, [("players", "prior")], draws)
    yield dict(split="2020", **result)


def stages(old, new, draws):
    def paths(batch):
        return indexed(r for r in csv_rows(batch/"paths.csv") if r["protocol"] == "history")

    a, b = paths(old), paths(new)
    if a.keys() != b.keys():
        raise ValueError("逐手覆盖不同")
    groups = defaultdict(list)
    for key, row in a.items():
        other = b[key]
        if any(row[k] != other[k] for k in ("match", "outcome", "league", "split")):
            raise ValueError(f"{key} 逐手目标不一致")
        if all(row[k] and other[k] for k in MILESTONES):
            r = dict(game=key, match=row["match"], outcome=int(row["outcome"]), league=row["league"])
            for k in MILESTONES:
                r["old_"+k], r[k] = float(row[k]), float(other[k])
            groups[row["split"]].append(r)
    for split, group in groups.items():
        for r in compared(group, [(k, "old_"+k) for k in MILESTONES], draws):
            yield dict(split=split, **r)


def compare(old, new, folder):
    configs = [verify_manifest(batch) for batch in (old, new)]
    draws = configs[1]["draws"]
    if configs[0]["prior"] != configs[1]["prior"]:
        raise ValueError("实力模型先验不同")
    groups = defaultdict(list)
    for row in forecasts(old, new, folder/"web.csv"):
        groups[row["split"]].append(row)
    if set(groups) != {"replication", "finals"}:
        raise ValueError("复查和年度总决赛须分开统计")
    metrics = []
    for split, rows in groups.items():
        pairs = [("pre", "old_pre"), ("post", "old_post"), ("web", "old_web"), ("lineup", "post")]
        for item in compared(rows, pairs, draws):
            metrics.append(dict(split=split, **item))
    metrics.extend(development(old, new, draws))
    write_csv(folder/"paired.csv", (r for rows in groups.values() for r in rows))
    write_csv(folder/"metrics.csv", metrics)
    write_csv(folder/"stages.csv", stages(old, new, draws))
    dump(folder/"manifest.json", dict(
        old=digest(old/"manifest.json"), new=digest(new/"manifest.json"), draws=draws,
        files={k:digest(folder/k) for k in ("web.csv", "paired.csv", "metrics.csv", "stages.csv")},
    ))
    return metrics


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--old", type=Path, required=True)
    cli.add_argument("--new", type=Path, default=DEFAULT)
    cli.add_argument("--folder", type=Path, required=True)
    args = cli.parse_args()
    for item in compare(args.old, args.new, args.folder):
        print(item["split"], item["model"], item["games"],
              *(round(item[k], 7) for k in ("base_loss", "loss", "delta", "low", "high", "base_brier", "brier")))
