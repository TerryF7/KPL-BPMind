"""开发期时间外概率的二级校准。锁阵增量的起点始终是同一局的赛前预测。"""

from dataclasses import dataclass

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit, logit

from .draft_signal import Effect

# 只对增加的一组信息加权，防止把战队实力算多遍。
BASE = {"broad": "players", "hero": "players", "priority": "players",
        "broad_mastery": "broad", "broad_pairs": "broad_mastery", "broad_latent": "broad_mastery",
        "mastery": "hero", "pairs": "mastery", "latent": "mastery"}


def logits(probabilities):
    p = np.asarray(probabilities)
    if not np.all(np.isfinite(p) & (p >= 0) & (p <= 1)):
        raise ValueError("预测概率必须在 0 和 1 之间")
    return logit(np.clip(p, 1e-10, 1-1e-10))


def _fit(x, y, offset, center, penalty, bounds):
    def objective(b):
        z = offset + x @ b
        residual = b - center
        loss = (np.logaddexp(0., z) - y*z).sum() + .5 * (penalty * residual**2).sum()
        return loss, x.T @ (expit(z) - y) + penalty * residual

    fit = minimize(objective, center, method="L-BFGS-B", jac=True, bounds=bounds,
                   options={"ftol": 1e-12, "gtol": 1e-7})
    if not fit.success or not np.all(np.isfinite(fit.x)):
        raise RuntimeError(f"概率校准未收敛 {fit.message}")
    return fit.x


@dataclass(frozen=True)
class Calibration:
    intercept: float
    slope: float
    effects: dict[str, float]

    def pre(self, player_prob):
        return self.intercept + self.slope * logits(player_prob)

    def post(self, probs):
        z = self.pre(probs["players"])
        for key, weight in self.effects.items():
            z = z + weight * (logits(probs[key]) - logits(probs[BASE[key]]))
        return z

    @classmethod
    def fit(cls, probs, labels, components):
        y = np.asarray(labels, float)
        if y.ndim != 1 or set(y) != {0., 1.} or not components:
            raise ValueError("校准需要二分类标签和阵容项")
        x = logits(probs["players"])
        before = np.column_stack([np.ones(len(y)), x])
        a, b = _fit(before, y, 0., np.array([0., 1.]), np.array([25., 4.]), [(-1., 1.), (0., 3.)])
        deltas = np.column_stack([logits(probs[key]) - logits(probs[BASE[key]]) for key in components])
        w = _fit(deltas, y, a + b*x, np.zeros(len(components)), 2., [(0., 2.)] * len(components))
        return cls(float(a), float(b), dict(zip(components, w.tolist(), strict=True)))

    def combine(self, book):
        """把不同时间尺度的拟合合并成一张阵容打分表，逐手模拟不用重复跑回归。"""
        n = len(book.index)+1
        single, ally, enemy = np.zeros(n), np.zeros((n, n)), np.zeros((n, n))
        experience = 0.
        for key, w in self.effects.items():
            for name, weight in ((key, w), (BASE[key], -w)):
                if name == "players" or not weight:
                    continue
                e = book.effects[name]
                single += weight * e.single
                experience += weight * e.experience
                if e.ally is not None:
                    ally += weight * e.ally
                    enemy += weight * e.enemy
        return Effect(single, experience, ally, enemy)
