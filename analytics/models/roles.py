"""从历史出场学习可摇摆分路，估计当前已选英雄占用哪些位置。"""

from collections import Counter
from functools import lru_cache
from itertools import permutations

import numpy as np

LANES = ("对抗路", "打野", "中路", "发育路", "游走")
_PERMS = {n: np.asarray(list(permutations(range(5), n))) for n in range(1, 5)}


class Roles:
    def __init__(self, reference, index):
        counts = Counter((p.hero, p.lane) for g in reference for s in g.teams for p in s.lineup)
        matrix = np.array([[counts[h, lane] + .1 for lane in LANES] for h in index])
        self.lane = matrix / matrix.sum(1, keepdims=True)
        self.index = index
        self.open_lanes = lru_cache(maxsize=4096)(self._open_lanes)

    def _open_lanes(self, picks):
        if not picks:
            return np.ones(len(self.index))
        # 未见过的英雄对五路等权。枚举所有一人一路的分配，不读取当前局的真实分路。
        dist = np.array([self.lane[self.index[h]] if h in self.index else np.full(5, .2)
                         for h in picks])
        perms = _PERMS[len(picks)]
        weights = dist[np.arange(len(picks)), perms].prod(1)
        filled = np.bincount(perms.ravel(), weights=np.repeat(weights, len(picks)), minlength=5)
        free = np.clip(1 - filled / weights.sum(), 0, 1)
        return (self.lane @ free) * 5 / (5 - len(picks))
