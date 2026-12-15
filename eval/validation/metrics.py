"""同一小局上配对，以系列赛为整块对各个模型同步重抽。"""

from collections import defaultdict

import numpy as np

from ..shared.bootstrap import paired_bands

CHOICE = {"turn": "popularity", "role": "turn", "ally": "role", "opponent": "role", "context": "role"}
COMPARISONS = {
    "outcome": {
        "side": "even", "elo": "even", "team": "side", "roster": "team", "hero": "roster",
        "raw_roster": "roster",
        "experience": "hero", "ally": "hero", "opponent": "hero", "joint": "hero",
    },
    "pick": CHOICE,
    "ban": CHOICE,
    "assignment": {"personal": "lane"},
}


def calibration(rows):
    bins = defaultdict(list)
    for r in rows:
        bins[min(4, int(5 * r.probability))].append(r.probability - r.outcome)
    return sum(abs(sum(v)) for v in bins.values()) / len(rows)


def compare(rows, draws=2000):
    by_task = defaultdict(lambda: defaultdict(list))
    for r in rows:
        by_task[r.task][r.model].append(r)
    results = []
    for task, models in by_task.items():
        comparisons = COMPARISONS[task]
        first = next(iter(models.values()))
        games = [r.game for r in first]
        if len(games) != len(set(games)) or any([r.game for r in rs] != games for rs in models.values()):
            raise ValueError(f"{task} 对照样本没有逐局对齐")
        matches = [r.match for r in first]
        leagues, indices = np.unique([r.league for r in first], return_inverse=True)
        scores = {name: np.array([(r.loss, r.brier) for r in rs]) for name, rs in models.items()}
        differences = np.column_stack([scores[name] - scores[base] for name, base in comparisons.items()])
        bands = paired_bands(matches, differences, draws)
        for i, (name, base) in enumerate(comparisons.items()):
            loss, brier = scores[name].mean(0)
            before, brier_before = scores[base].mean(0)
            deltas = differences[:, 2*i]
            per_event = np.bincount(indices, weights=deltas) / np.bincount(indices)
            results.append(dict(
                task=task, model=name, base=base, games=len(games), series=len(set(matches)),
                units=sum(r.units for r in first), events=len(leagues), event_wins=int(sum(per_event < 0)),
                macro_delta=float(per_event.mean()), loss=float(loss), base_loss=float(before),
                delta_loss=float(loss-before), lower=bands[2*i][0], upper=bands[2*i][1],
                brier=float(brier), base_brier=float(brier_before), delta_brier=float(brier-brier_before),
                brier_low=bands[2*i+1][0], brier_high=bands[2*i+1][1],
                ece5=calibration(models[name]) if task == "outcome" else None,
            ))
    return results
