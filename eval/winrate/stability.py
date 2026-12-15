"""每个回放窗取第一局可回放比赛，换随机种子和抽样数后复核首选稳定性。"""

import argparse
import json
from collections import defaultdict
from statistics import fmean

from analytics.models.policy import Board
from analytics.models.rollout import seed_for
from analytics.models.strength import Fixture

from . import DEFAULT
from ..shared.files import csv_rows, write_csv
from .replay import models
from .schedule import schedule


def audit(batch, samples=4096):
    from scipy.special import expit

    lock = json.loads((batch/"lock.json").read_text())
    windows = {w.key:w for w in schedule()}
    saved = defaultdict(list)
    for row in csv_rows(batch / "turns.csv.gz"):
        rows = saved[row["window"]]
        if not rows or rows[0]["game"] == row["game"]:
            rows.append(row)

    comparisons = defaultdict(list)
    for key, rows in saved.items():
        w = windows[key]
        g = next(g for g in w.target if g.id == rows[0]["game"])
        cal, strength, rollouts = models(w, windows[key.replace("history/", "recent/")], lock)
        rollout = rollouts[len(g.turns)-7]
        pre = cal.pre(strength.project([Fixture.before(g)]).probability[0])
        if abs(expit(pre)-float(rows[0]["pre"])) > 1e-10:
            raise ValueError("赛前概率不一致")
        board = Board(tuple(s.spent for s in g.teams))
        for i, (move, row) in enumerate(zip(rollout.policy.moves, rows, strict=True)):
            seed = seed_for("sensitivity/"+w.key, g.id, i)
            check = rollout.simulate(pre, board, seed, samples)
            if check.supported and row["before"]:
                if row["actions"] != "|".join("+".join(a) for a in check.actions):
                    raise ValueError("独立复核的候选不一致")
                x = check.compare(move.side)
                comparisons[w.protocol, move.label].append((
                    x["selected"] == int(row["selected"]), x["stable"], x["mc_se"], x["gain"],
                    abs(float(check.blue[0].mean())-float(row["before"]))))
            board = board.push(move, g.turns[i].heroes)
    for (protocol, kind), vals in comparisons.items():
        same, stable, se, gain, change = tuple(zip(*vals, strict=True))
        yield dict(protocol=protocol, kind=kind, decisions=len(vals), samples=samples,
                   match=fmean(same), independent_halves=fmean(stable), mean_se=fmean(se),
                   model_delta=fmean(gain), mean_abs_change=fmean(change), max_abs_change=max(change))


if __name__ == "__main__":
    from pathlib import Path
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, default=DEFAULT)
    parser.add_argument("--samples", type=int, default=4096)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    write_csv(args.output, audit(args.batch, args.samples))
