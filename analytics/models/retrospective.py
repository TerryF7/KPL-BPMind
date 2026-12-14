"""整届复盘。这里允许同届其他场的信息，不能将输出作为历史赛前特征。"""

from dataclasses import dataclass

import numpy as np

from .outcome import HERO, JOINT, Model, fit, freeze, interval, labels_for, resample, signed_pair


@dataclass
class Retrospective:
    model: Model
    samples: dict
    expected: dict[str, float]


def analyze(event, draws):
    games = event.drafts
    drafts = [freeze(g, retrospective=True) for g in games]
    labels = labels_for(games)
    matches = [g.match for g in games]
    full = fit(drafts, labels, JOINT)
    keys = [k for k in full.index if k[0] in ("roster", "hero", "ally", "opponent")]
    samples = resample(full, drafts, labels, matches, keys, draws, int(event.id) + 1)

    # 留整场重拟合。每名选手的超额胜负参照不使用本系列任何赛果。
    expected = {}
    series = np.asarray(matches)
    for match in sorted(set(matches)):
        train = np.flatnonzero(series != match)
        test = np.flatnonzero(series == match)
        if len(train):
            model = fit([drafts[i] for i in train], [labels[i] for i in train], HERO)
            for i, p in zip(test, model.predict([drafts[i] for i in test]), strict=True):
                expected[games[i].id] = float(p)
    return Retrospective(full, samples, expected)


def attach_effects(review, heroes, same, versus):
    def add(row, key, sign=1):
        # 低覆盖不发布高低判断。展示的稳定方向仍可能是多重比较的结果。
        multi = len(key) > 2
        count = row["games"] if multi else row["picks"]
        supported = count >= (10 if multi else 15) and row["series"] >= 6 and row["teams"] >= 3
        values = review.samples.get(key)
        low, high = interval(sign * values if supported and values is not None else None)
        row.update(adjusted=sign * review.model.coefficient(*key) if supported else None,
                   p05=low, p95=high, support="covered" if supported else "limited")

    for h in heroes:
        add(h, ("hero", h["hero"]))
    for pair in same:
        add(pair, ("ally", pair["hero"], pair["partner"]))
    for pair in versus:
        key, sign = signed_pair(pair["hero"], pair["opponent"])
        add(pair, ("opponent", *key), sign)
