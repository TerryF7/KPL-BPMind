"""仅用已完赛比赛构造阵容经验。当前局的选手和英雄不可提前配对。"""

from collections import Counter
from itertools import groupby
from math import log1p

import numpy as np
from scipy.optimize import linear_sum_assignment

from ..models.outcome import freeze


class Experience:
    def __init__(self):
        self.uses = Counter()

    def update(self, games):
        for game in games:
            for team in game.teams:
                if team.known:
                    self.uses.update((team.id, p.name, p.hero) for p in team.lineup)

    def value(self, club):
        if not club.team:
            return 0.0
        matrix = np.array([[log1p(self.uses[club.team, name, h]) for h in club.picks]
                           for name in club.roster])
        rows, cols = linear_sum_assignment(matrix, maximize=True)
        return float(matrix[rows, cols].mean())

    def snapshot(self, game):
        draft = freeze(game)
        difference = self.value(draft.blue) - self.value(draft.red)
        return freeze(game, experience=difference)


def historical_drafts(reference, target):
    """整日冻结。训练样本只用前一日已结束的记录。目标期内不写回历史。"""
    if (not reference or not target or any(not g.timed for g in (*reference, *target))
            or max(g.end[:10] for g in reference) >= min(g.day for g in target)
            or {g.match for g in reference} & {g.match for g in target}):
        raise ValueError("历史窗口必须整场隔离且在目标日之前完赛")
    store = Experience()
    earlier = sorted(reference, key=lambda g: g.end)
    ready = 0
    train = {}
    for day, rows in groupby(sorted(reference, key=lambda g: g.day), key=lambda g: g.day):
        while ready < len(earlier) and earlier[ready].end[:10] < day:
            store.update([earlier[ready]])
            ready += 1
        for game in rows:
            train[game.id] = store.snapshot(game)
    store.update(earlier[ready:])
    return [train[g.id] for g in reference], [store.snapshot(g) for g in target]
