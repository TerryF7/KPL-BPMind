"""参考期学习已揭示选择。概率对应本轮随机一个名额，同轮双选等权。"""

from collections import Counter
from dataclasses import dataclass
from math import sqrt

import numpy as np

from ..decisions import exposures, replay
from .roles import Roles

OTHER = "<unseen>"
PASS = "<ineffective>"


@dataclass
class Frequency:
    base: np.ndarray
    by_turn: np.ndarray


class Choice:
    def __init__(self, reference):
        # 只能从过去的 BP 记录建立字典。目标期新英雄集中在单独一个类别。
        pool = sorted({h for g in reference for t in g.turns for h in t.heroes})
        if not pool or any(g.blind for g in reference):
            raise ValueError("需要普通局参考禁选数据")
        self.index = {h: i for i, h in enumerate([*pool, OTHER, PASS])}
        self.roles = Roles(reference, self.index)
        self.ally, self.opponent = self._associations(reference)
        windows = list(exposures(reference, pool, include_context=False))
        sizes = Counter((pos.ban_slots, pos.number) for g in reference for pos, _ in replay(g))
        self.frequencies = {}
        for kind in ("ban", "pick"):
            selected = [w for w in windows if w.turn.kind == kind]
            if not selected:
                continue
            taken = sum(w.chosen for w in selected)
            available = sum(w.available for w in selected)
            prior = (taken + .5) / (available + 10)
            for w in selected:
                n = sizes[w.key]
                base = taken + .5
                by_turn = (w.chosen + 12 * prior) / (w.available + 12)
                p_pass = (n - w.chosen.sum() + .5) / (n + 10) if kind == "ban" else 0
                self.frequencies[w.key] = Frequency(
                    np.append(base, [.5, p_pass * base.sum()]),
                    np.append(by_turn, [.5 / (n + 10), p_pass]),
                )

    def _associations(self, reference):
        # 跨轮汇总已完赛阵容，避免为每个罕见组合、每一轮各拟合一个值。
        picks = np.zeros((2 * len(reference), len(self.index)))
        for i, game in enumerate(reference):
            for j, team in enumerate(game.teams):
                picks[2*i+j, [self.index[h] for h in team.picks]] = 1
        totals = picks.sum(0)
        prior = (totals + .5) / (len(picks) + 10)

        def log_lift(partners):
            rates = (picks.T @ partners + 12 * prior) / (totals[:, None] + 12)
            result = np.log(rates / prior)
            result[:, -2:] = 0
            return result

        return log_lift(picks), log_lift(picks[np.arange(len(picks)) ^ 1])

    def _context(self, matrix, heroes):
        ids = [self.index[h] for h in heroes if h in self.index]
        return matrix[ids].sum(0) / sqrt(len(ids)) if ids else np.zeros(len(self.index))

    def predict(self, pos):
        frequency = self.frequencies[pos.ban_slots, pos.number]
        blocked = [self.index[h] for h in pos.blocked if h in self.index]

        def normalize(weights):
            p = weights.copy()
            p[blocked] = 0
            return p / p.sum()

        # Pick 看本队还缺什么。Ban 看若不禁，对手可补什么。
        target, other = (pos.own, pos.enemy) if pos.kind == "pick" else (pos.enemy, pos.own)
        role = frequency.by_turn * self.roles.open_lanes(target)
        same = .5 * self._context(self.ally, target)
        versus = .25 * self._context(self.opponent, other)
        return {
            "popularity": normalize(frequency.base),
            "turn": normalize(frequency.by_turn),
            "role": normalize(role),
            "ally": normalize(role * np.exp(same)),
            "opponent": normalize(role * np.exp(versus)),
            "context": normalize(role * np.exp(same + versus)),
        }

    def labels(self, pos, actions):
        if pos.kind == "pick" and (not actions or pos.blocked.intersection(actions)):
            raise ValueError(f"{pos.game} 实际选择不在历史可用池中")
        targets = [self.index.get(h, self.index[OTHER]) for h in actions if h not in pos.blocked]
        return targets or [self.index[PASS]]
