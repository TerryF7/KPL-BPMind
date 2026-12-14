"""给定本局五人和五名英雄，用参考期分路与个人履历预测一一对应关系。"""

from collections import Counter
from itertools import permutations

import numpy as np
from scipy.special import softmax

from ..models.roles import LANES

_PERMUTATIONS = np.asarray(list(permutations(range(5))))
_ROWS = np.arange(5)


class Assignment:
    def __init__(self, reference):
        self.players, self.heroes, self.uses = Counter(), Counter(), Counter()
        for game in reference:
            for team in game.teams:
                for p in team.lineup:
                    self.heroes[p.hero, p.lane] += 1
                    if team.known:
                        self.players[team.id, p.name, p.lane] += 1
                        self.uses[team.id, p.name, p.hero] += 1

    def predict(self, club):
        if not club.team:
            raise ValueError("选手分析仅限当时已知的 KPL 战队")

        def distribution(rows):
            counts = .1 + np.asarray(rows)
            return counts / counts.sum(1, keepdims=True)

        lanes = distribution([[self.players[club.team, name, lane] for lane in LANES]
                              for name in club.roster])
        roles = distribution([[self.heroes[hero, lane] for lane in LANES] for hero in club.picks])
        log_role = np.log(lanes @ roles.T)
        seen = np.array([[self.uses[club.team, name, hero] for hero in club.picks]
                         for name in club.roster])
        return {"lane": self._probabilities(log_role),
                "personal": self._probabilities(log_role + .5 * np.log1p(seen))}

    @staticmethod
    def _probabilities(weights):
        return softmax(weights[_ROWS, _PERMUTATIONS].sum(1))

    @staticmethod
    def label(club, actual):
        if set(actual) != set(club.roster) or set(actual.values()) != set(club.picks):
            raise ValueError("选手或英雄不匹配")
        indices = [club.picks.index(actual[name]) for name in club.roster]
        return int(np.flatnonzero((_PERMUTATIONS == indices).all(1))[0])
