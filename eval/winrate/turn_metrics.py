"""模拟策略诊断与真实胜负的逐阶段预测检验。多轮先聚合到小局，再整场配对。"""

import json
from collections import Counter, defaultdict
from itertools import groupby
from statistics import fmean

import numpy as np

from ..shared.bootstrap import paired_bands
from ..shared.files import csv_rows, write_csv
from .metrics import compared

MILESTONES = {
    "start": 0, "first_bans": 4, "first_pick": 5, "first_picks": 8, "second_bans": -3,
    "red_four": -2, "blue_five": -1,
}


def trajectory(rows):
    first = rows[0]
    if (len(rows) != int(first["bans"])+7 or [int(r["turn"]) for r in rows] != list(range(1, len(rows)+1))
            or any(a["after"] != b["before"] for a, b in zip(rows, rows[1:]))
            or rows[-1]["after"] != first["post"]):
        raise ValueError("逐手预测不连续")
    summary = {k: first[k] for k in ("protocol", "split", "league", "match", "game", "number")}
    summary.update(outcome=int(first["outcome"]), pre=float(first["pre"]), post=float(first["post"]))
    for key, i in MILESTONES.items():
        summary[key] = float(rows[i]["before"]) if rows[i]["before"] else None
    return summary


def describe_turns(rows, samples, draws):
    valid = [r for r in rows if r["before"]]
    if not valid:
        raise ValueError("该类轮次没有可模拟路径")
    by_game, matches = [], []
    for _, group in groupby(valid, key=lambda r: r["game"]):
        game = list(group)
        matches.append(game[0]["match"])
        by_game.append([fmean(float(r[k]) for r in game) for k in ("gain", "vs_mode")])
    gains = np.asarray(by_game)
    bands = paired_bands(matches, gains, draws)
    support = Counter(r["observed"] for r in rows)
    def average(key):
        values = [float(r[key]) for r in valid if r[key]]
        return fmean(values) if values else None

    def brier(key):
        return fmean(float(r[key+"_brier"]) for r in rows)

    return dict(decisions=len(rows), simulated=len(valid), games=len(by_game), series=len(set(matches)),
                covered=support["covered"], unseen=support["unseen"], role_miss=support["role"],
                empty_or_spent=support["pass_or_spent"], relaxed=sum(int(r["relaxed"]) for r in rows),
                retained=sum(int(r["kept"]) for r in rows)/(len(rows)*samples),
                partial_mass=sum(float(r["mass"]) < 1-1e-8 for r in rows),
                exact=sum(int(r["exact"]) for r in valid),
                choice_brier=brier("joint"), role_brier=brier("role"),
                stable=average("stable"), consistent=average("consistent"),
                same_scorer=average("same_scorer"), both_positive=average("both_positive"),
                robust=fmean(int(all(r[k] == "1" for k in ("stable", "consistent", "same_scorer",
                                                              "both_positive")) and float(r["gain"])>0
                                 and r["selected"] == r["priority_top"] and r["relaxed"]=="0" and r["support"]=="3") for r in valid),
                priority_gain=average("priority_gain"), broad_gain=average("broad_gain"),
                compared_role=sum(bool(r["consistent"]) for r in valid),
                gain=gains[:, 0].mean(), gain_low=bands[0][0], gain_high=bands[0][1],
                vs_mode=gains[:, 1].mean(), mode_low=bands[1][0], mode_high=bands[1][1],
                role_gain=average("role_gain"), mc_se=average("mc_se"))


def information(batch, draws):
    # 赛前预测可能已从当局之前的全局消耗中获益。用同一可用池的空前缀作额外对照。
    groups = defaultdict(list)
    for row in csv_rows(batch/"paths.csv"):
        if not row["start"]:
            continue
        subset = {k:row[k] for k in ("league", "game", "match")}
        subset.update(outcome=int(row["outcome"]), number=int(row["number"]), post=float(row["post"]),
                      start=float(row["start"]), pre=float(row["pre"]))
        groups[row["protocol"], row["split"]].append(subset)
    info = []
    for (protocol, split), games in groups.items():
        for game_number, items in (("all", games), ("first", [g for g in games if g["number"] == 1]),
                                   ("later", [g for g in games if g["number"] > 1])):
            if not items:
                continue
            rows = compared(items, [("start","pre"), ("post","start")], draws)
            info.extend(dict(protocol=protocol, split=split, sample=game_number, **r) for r in rows)
    write_csv(batch/"information.csv", info)
    return info


def summarize_turns(batch, draws):
    samples = json.loads((batch / "replay.json").read_text())["samples"]
    turns = defaultdict(list)
    stages = defaultdict(list)
    for _, values in groupby(csv_rows(batch / "turns.csv.gz"), key=lambda r: (r["protocol"], r["game"])):
        group = list(values)
        row = trajectory(group)
        key = row["protocol"], row["split"]
        stages[key].append(row)
        for step in group:
            turns[*key, step["kind"]].append(step)
    summaries, metrics, paths = [], [], []
    for (protocol, split, kind), rows in turns.items():
        stat = describe_turns(rows, samples, draws)
        summaries.append(dict(protocol=protocol, split=split, kind=kind, **stat))
    for (protocol, split), games in stages.items():
        paths.extend(games)
        usable = [g for g in games if all(g[k] is not None for k in MILESTONES)]
        models = [*MILESTONES, "post"]
        pairs = [(k, "pre") for k in models] + list(zip(models[1:], models))
        for item in compared(usable, pairs, draws):
            metrics.append(dict(protocol=protocol, split=split, available=len(games), **item))
    write_csv(batch / "paths.csv", paths)
    write_csv(batch / "stages.csv", metrics)
    write_csv(batch / "turn_metrics.csv", summaries)
    information(batch, draws)
    return summaries
