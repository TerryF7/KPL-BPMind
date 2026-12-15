"""只读复查批次。重新核对时间窗、旧基线、逐手可用池和真实胜负评分。"""

import argparse
import json
from itertools import groupby
from math import log
from pathlib import Path
from statistics import fmean

from analytics.models.policy import Board, Move
from kpl_core.dataset import SHA256, VERSION, digest

from . import DEFAULT
from ..shared.files import csv_rows
from .schedule import eligible, schedule


def check(ok, evidence):
    if not ok:
        raise ValueError(f"批次校验失败 {evidence}")


def verify_manifest(batch):
    config = json.loads((batch / "manifest.json").read_text())
    check((config["version"], config["sha256"]) == (VERSION, SHA256), "数据集版本")
    required = {"lock.json", "development.csv.gz", "evaluation.csv.gz", "predictions.csv.gz",
                "turns.csv.gz", "metrics.csv", "gates.json", "paths.csv", "report.md"}
    check(required.issubset(config["files"]), "缺少必要文件")
    for name, expected in config["files"].items():
        check(Path(name).name == name and digest(batch/name) == expected, name)
    lock = json.loads((batch/"lock.json").read_text())
    check((lock["version"], lock["sha256"], lock["fit_sha256"]) ==
          (VERSION, SHA256, config["files"]["development.csv.gz"]), "开发期冻结记录")
    return config


def verify_checks(batch):
    folder = batch/"checks"
    if not folder.exists():
        return 0
    audit = json.loads((folder/"manifest.json").read_text())
    check(audit["batch_sha256"] == digest(batch/"manifest.json"), "补充复核引用的主批次不同")
    required = {"choice.csv", "lineups.csv", "stability.csv", "case.json", "report.md"}
    check(set(audit["files"]) == required, "补充复核缺少文件")
    for name, expected in audit["files"].items():
        check(digest(folder/name) == expected, name)
    return len(required)


def index(row):
    return row["window"], row["game"]


def check_baselines(scores, old):
    remaining = {(w, game, model) for w, game in scores if not w.startswith("history/")
                 for model in ("team", "elo")}
    count = len(remaining)
    for r in csv_rows(old):
        if r["task"] != "outcome" or r["model"] not in ("team", "elo"):
            continue
        key = (*index(r), r["model"])
        check(key in remaining, key)
        remaining.remove(key)
        s = scores[index(r)]
        name = "bt" if r["model"] == "team" else "elo"
        check(s["outcome"] == r["outcome"] and abs(float(s[name])-float(r["probability"])) < 1e-10, key)
    check(not remaining, "旧基线未配齐")
    return count


def check_board(game, records, pred):
    board = Board(tuple(s.spent for s in game.teams))
    candidates = 0
    previous = None
    for i, (r, actual) in enumerate(zip(records, game.turns, strict=True), 1):
        move = Move(actual.side, actual.kind, len(actual.heroes) if actual.kind == "pick" else 1)
        check((r["kind"], int(r["side"]), int(r["turn"]), int(r["number"])) ==
              (move.label, move.side, i, game.number), (game.id, i))
        check(r["actual"] == "+".join(sorted(actual.heroes)), (game.id, i, "揭示"))
        if i > 1:
            check(previous == r["before"], (game.id, i, "概率轨迹中断"))
        previous = r["after"]
        check(r["outcome"] == pred["outcome"], game.id)
        for name in ("pre", "post"):
            check(abs(float(r[name]) - float(pred[name])) < 1e-10, (game.id, name))
        actions = r["actions"].split("|") if r["actions"] else []
        check(len(set(actions)) == len(actions) == int(r["support"]), (game.id, "候选数"))
        for action in actions:
            heroes = tuple(action.split("+"))
            check(not board.blocked(move).intersection(heroes), (game.id, i, heroes))
            board.push(move, heroes)
            candidates += 1
        if r["before"]:
            check(0 <= int(r["selected"]) < len(actions) and len(r["action_values"].split("|")) == len(actions),
                  (game.id, "模拟结果"))
            check(all(0 <= float(p) <= 1 for p in r["action_values"].split("|")), game.id)
        board = board.push(move, actual.heroes)
    check(abs(float(previous)-float(pred["post"])) < 1e-10, (game.id, "锁阵"))
    return candidates


def verify(batch, baseline=None, *, first_season=None):
    manifest = verify_manifest(batch)
    windows = {w.key:w for w in schedule(first_season=first_season)}
    check(len(windows) == manifest["windows"], "窗口数")
    scores, evaluation, windows_seen = {}, set(), set()
    for stem in ("development", "evaluation"):
        ledger = json.loads((batch/f"{stem}.json").read_text())["windows"]
        expected = set()
        for item in ledger:
            w = windows[item["window"]]
            check(w.key not in windows_seen, w.key)
            windows_seen.add(w.key)
            check({k:v for k,v in item.items() if k != "scored"} == w.manifest(), w.key)
            check((stem == "development") == (w.league[:4] <= "2024"), w.key)
            relevant = eligible(w.target) if eligible(w.reference) else ()
            check(item["scored"] == len(relevant), w.key)
            expected.update((w.key,g.id,str(int(g.winner == 0))) for g in relevant)
        for row in csv_rows(batch/f"{stem}.csv.gz"):
            key = index(row)
            check(key not in scores, key)
            expected.remove((*key,row["outcome"]))
            scores[key] = row
            if stem == "evaluation":
                evaluation.add(key)
        check(not expected, stem)
    check(windows_seen == windows.keys(), "未登记目标")
    old = check_baselines(scores, baseline) if baseline else None
    preds = {}
    for r in csv_rows(batch/"predictions.csv.gz"):
        key = index(r)
        check(key in evaluation and key not in preds and r["outcome"] == scores[key]["outcome"], key)
        check(all(0 < float(r[n]) < 1 for n in ("pre","post")), key)
        preds[key] = r
    check(preds.keys() == evaluation, "评估样本")
    checks = 0
    for r in csv_rows(batch/"metrics.csv"):
        if r["model"] != "post" or r["base"] != "pre":
            continue
        items = [p for p in preds.values() if (p["protocol"],p["split"]) == (r["protocol"], r["split"])]
        for model, prefix in (("pre","base_"), ("post","")):
            pairs = [(float(p[model]), int(p["outcome"])) for p in items]
            ll = fmean(-log(p if y else 1-p) for p, y in pairs)
            bs = fmean((y-p)**2 for p, y in pairs)
            check(abs(ll-float(r[prefix+"loss"])) < 1e-10 and abs(bs-float(r[prefix+"brier"])) < 1e-10,
                  (model, r["protocol"], r["split"]))
            checks += 1
    played, turns, candidates = set(), 0, 0
    for key, group in groupby(csv_rows(batch/"turns.csv.gz"), key=index):
        check(key not in played, key)
        played.add(key)
        game = next(g for g in windows[key[0]].target if g.id == key[1])
        check(game.pool_known, key)
        candidates += check_board(game, group, preds[key])
        turns += len(game.turns)
    replay = json.loads((batch/"replay.json").read_text())
    check(turns == replay["decisions"] and len(played) == sum(1 for _ in csv_rows(batch/"paths.csv")), "逐轮覆盖")
    return dict(version=VERSION, files=len(manifest["files"]), supplemental_files=verify_checks(batch),
                windows=len(windows), forecasts=len(scores),
                baseline_values=old, evaluation=len(preds), metric_checks=checks,
                replay_games=len(played), turns=turns, candidates=candidates)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--batch", type=Path, default=DEFAULT)
    cli.add_argument("--baseline", type=Path, help="可选，Phase 6 的 scores.csv.gz")
    cli.add_argument("--first-season", type=int, help="仅复核旧批次时显式限制最早赛季")
    opts = cli.parse_args()
    print(json.dumps(verify(opts.batch, opts.baseline, first_season=opts.first_season), indent=2))
