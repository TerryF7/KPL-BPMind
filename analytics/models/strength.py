"""赛前实力。时间加权的 BT 与队内分层模型，预测接口看不到本局英雄和赛果。"""

from dataclasses import dataclass
from datetime import date, timedelta
from math import sqrt

import numpy as np
from numpy.polynomial.hermite import hermgauss
from scipy.linalg import cho_factor, cho_solve
from scipy.sparse import csr_matrix
from scipy.special import expit

from .outcome import _solve, labels_for

_NODES, _WEIGHTS = hermgauss(15)
_GROUPS = ({"S": 1, "A": 0, "B": -1}, {"大师": .5, "精英": -.5})


@dataclass(frozen=True, slots=True)
class Fixture:
    season: str
    teams: tuple[str | None, str | None]
    rosters: tuple[tuple[str, ...], tuple[str, ...]]
    groups: tuple[str | None, str | None]

    @classmethod
    def before(cls, game):
        # 当前五人集合是假设已知信息。出场记录的行顺序、英雄与分路一律不传入。
        return cls(game.league[:4],
                   tuple(s.id if s.known else None for s in game.teams),
                   tuple(s.roster if s.known else () for s in game.teams),
                   tuple(s.group if s.known else None for s in game.teams))

    @property
    def tier_gap(self):
        a, b = self.groups
        for mapping in _GROUPS:
            if a in mapping and b in mapping:
                return mapping[a] - mapping[b]
        return 0


def training_window(games, cutoff):
    """冻结到目标首日零时。短窗不得从外部补入其他比赛。"""
    items = tuple(games)
    if not items or any(g.blind or not g.timed or g.end[:10] >= cutoff.isoformat() for g in items):
        raise ValueError("只接受目标日之前已结束的普通局")
    if len({g.id for g in items}) != len(items):
        raise ValueError("参考局重复")
    return items


def weights(games, cutoff, half_life):
    if half_life <= 0:
        raise ValueError("半衰期必须为正")
    yesterday = cutoff - timedelta(days=1)
    age = [(yesterday - date.fromisoformat(g.end[:10])).days for g in games]
    if min(age) < 0:
        raise ValueError("目标当日或未来数据")
    return np.exp2(-np.asarray(age) / half_life)


@dataclass(frozen=True)
class Prior:
    """各项是 log-odds 先验标准差。保持完整首发组合的边际先验强度近似可比。"""
    half_life: float = 135
    player: float = 0.
    lineup: float = 0.

    def __post_init__(self):
        if not (self.half_life > 0 and self.player >= 0 and self.lineup >= 0
                and 5*self.player**2 + self.lineup**2 < .5**2):
            raise ValueError("无效半衰期或队内先验尺度")

    @property
    def team(self):
        return sqrt(.5**2 - 5*self.player**2 - self.lineup**2)

    def terms(self, fixture):
        yield ("blue",), .22
        a, b = fixture.teams
        if bool(a) != bool(b):
            yield ("league",), .7 if a else -.7
        for team, roster, sign in zip(fixture.teams, fixture.rosters, (1, -1), strict=True):
            if not team:
                continue
            yield ("team", team), sign * self.team
            if self.player:
                for name in roster:
                    yield ("player", team, fixture.season, name), sign * self.player
            if self.lineup and roster:
                yield ("five", team, fixture.season, roster), sign * self.lineup


TEAM = Prior()
FIVE = Prior(lineup=.24)
PLAYERS = Prior(player=.12)
HIERARCHY = Prior(player=.12, lineup=.15)


def design(rows, index=None):
    """未观察过的随机效应均值为零，预测方差仍包括先验方差。"""
    learn = index is None
    if learn:
        index = {}
    values, columns, ptr, unseen = [], [], [0], []
    for terms in rows:
        variance = 0.
        for key, value in terms:
            if learn:
                index.setdefault(key, len(index))
            if key in index:
                values.append(value)
                columns.append(index[key])
            else:
                variance += value**2
        ptr.append(len(values))
        unseen.append(variance)
    x = csr_matrix((values, columns, ptr), shape=(len(unseen), len(index)))
    return x, index, np.array(unseen)


@dataclass(frozen=True)
class Projection:
    mean: np.ndarray
    sd: np.ndarray

    @property
    def probability(self):
        # Gauss-Hermite 积分近似 E[sigmoid(z)]，防止冷启动时直接套用点估计。
        z = self.mean[:, None] + np.sqrt(2) * self.sd[:, None] * _NODES
        return expit(z) @ _WEIGHTS / np.sqrt(np.pi)

    def interval(self):
        return expit(self.mean - 1.96*self.sd), expit(self.mean + 1.96*self.sd)


@dataclass
class Strength:
    prior: Prior
    index: dict
    theta: np.ndarray
    precision: tuple

    @classmethod
    def fit(cls, games, cutoff, prior=HIERARCHY):
        rows = training_window(games, cutoff)
        x, index, _ = design(prior.terms(Fixture.before(g)) for g in rows)
        w = weights(rows, cutoff, prior.half_life)
        theta = _solve(x, np.asarray(labels_for(rows)), w)
        p = expit(x @ theta)
        # 预缩放后的独立 N(0,1) 构成单位精度，后验为 MAP 处的 Laplace 近似。
        h = (x.T @ x.multiply((w*p*(1-p))[:, None])).toarray()
        h.flat[::len(index)+1] += 1
        return cls(prior, index, theta, cho_factor(h))

    def project(self, fixtures):
        x, _, unseen = design((self.prior.terms(f) for f in fixtures), self.index)
        u = x.toarray()
        variance = unseen + np.einsum("ij,ji->i", u, cho_solve(self.precision, u.T))
        return Projection(x @ self.theta, np.sqrt(np.maximum(variance, 0.)))
