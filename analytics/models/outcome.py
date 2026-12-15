"""带正则的成对比较。球队、阵容和双方英雄采用符号相反的特征。"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations, product

import numpy as np
from scipy.optimize import minimize
from scipy.sparse import csr_matrix
from scipy.special import expit

from ..events import Game

# 单位为 log-odds。特征预缩放等价于固定高斯先验，避免稀有组合完全分离。
SCALE = {"side": .5, "kpl": .8, "team": .75, "roster": .40, "hero": .20,
         "experience": .25, "ally": .085, "opponent": .075}
SIDE = ("side",)
TEAM = (*SIDE, "kpl", "team")
ROSTER = (*TEAM, "roster")
HERO = (*ROSTER, "hero")
JOINT = (*HERO, "ally", "opponent")


@dataclass(frozen=True)
class Club:
    team: str | None
    roster: tuple[str, ...]
    picks: tuple[str, ...]


@dataclass(frozen=True)
class Draft:
    blue: Club
    red: Club
    experience: float = 0.0


def freeze(game: Game, *, retrospective=False, experience=0.0) -> Draft:
    """只暴露当前五人集合和阵容集合。非 KPL 队无球队或选手标识。"""
    def club(side):
        eligible = side.kpl if retrospective else side.known
        return Club(side.id if eligible else None, side.roster if eligible else (), side.picks)

    return Draft(club(game.teams[0]), club(game.teams[1]), experience)


def roster_mix(drafts, weights=None):
    counts = defaultdict(Counter)
    for i, draft in enumerate(drafts):
        for side in (draft.blue, draft.red):
            if side.team:
                counts[side.team][side.roster] += 1.0 if weights is None else weights[i]
    return {team: {r: n / ratios.total() for r, n in ratios.items()}
            for team, ratios in counts.items()}


def signed_pair(a, b):
    return ((a, b), 1) if a < b else ((b, a), -1)


def features(draft, mix, terms):
    yield ("side",), 1
    if "kpl" in terms:
        yield ("kpl",), int(bool(draft.blue.team)) - int(bool(draft.red.team))
    if "experience" in terms:
        yield ("experience",), draft.experience
    for side, sign in ((draft.blue, 1), (draft.red, -1)):
        if "team" in terms and side.team:
            yield ("team", side.team), sign
        if "roster" in terms and side.team:
            # 队内按训练期出场频率中心化。新五人组回到战队均值。
            share = mix.get(side.team, {})
            if side.roster in share:
                for lineup, prob in share.items():
                    yield ("roster", side.team, lineup), sign * ((side.roster == lineup) - prob)
        if "hero" in terms:
            for hero in side.picks:
                yield ("hero", hero), sign
        if "ally" in terms:
            for a, b in combinations(side.picks, 2):
                yield ("ally", a, b), sign
    if "opponent" in terms:
        for a, b in product(draft.blue.picks, draft.red.picks):
            pair, sign = signed_pair(a, b)
            yield ("opponent", *pair), sign


def design(drafts, mix, terms, index=None):
    learn = index is None
    if learn:
        index = {}
    data, col, ptr = [], [], [0]
    for draft in drafts:
        for key, value in features(draft, mix, terms):
            if not value or (not learn and key not in index):
                continue
            col.append(index.setdefault(key, len(index)) if learn else index[key])
            data.append(value * SCALE[key[0]])
        ptr.append(len(data))
    return csr_matrix((data, col, ptr), shape=(len(drafts), len(index))), index


@dataclass
class Model:
    terms: tuple[str, ...]
    mix: dict
    index: dict
    theta: np.ndarray

    def predict(self, drafts):
        x, _ = design(drafts, self.mix, self.terms, self.index)
        return expit(x @ self.theta)

    def coefficient(self, *key):
        return float(self.theta[self.index[key]] * SCALE[key[0]]) if key in self.index else 0.0


def _solve(x, y, weights, initial=None):
    xt = x.T

    def objective(theta):
        z = x @ theta
        loss = weights @ (np.logaddexp(0, z) - y * z) + .5 * (theta @ theta)
        return loss, xt @ (weights * (expit(z) - y)) + theta

    result = minimize(objective, np.zeros(x.shape[1]) if initial is None else initial,
                      jac=True, method="L-BFGS-B", options={"ftol": 1e-10, "gtol": 1e-5, "maxls": 60})
    if not result.success or not np.isfinite(result.x).all():
        raise RuntimeError(f"模型未收敛 {result.message}")
    return result.x


def fit(drafts, labels, terms=TEAM, weights=None):
    if not drafts or len(drafts) != len(labels):
        raise ValueError("需要有标签的训练阵容")
    if "hero" in terms and any(set(d.blue.picks) & set(d.red.picks) for d in drafts):
        raise ValueError("含镜像阵容的巅峰对决不进入英雄模型")
    w = np.ones(len(drafts)) if weights is None else np.asarray(weights, dtype=float)
    if w.shape != (len(drafts),) or not np.all(np.isfinite(w) & (w > 0)):
        raise ValueError("训练权重必须为正数")
    mix = roster_mix(drafts, w) if "roster" in terms else {}
    x, index = design(drafts, mix, terms)
    theta = _solve(x, np.asarray(labels, float), w)
    return Model(terms, mix, index, theta)


def resample(model, drafts, labels, matches, keys, draws, seed):
    """固定设计与中心化基准，以系列赛为整块重抽并重新拟合。输出稳定区间。"""
    keys = [k for k in keys if k in model.index]
    if not keys or not draws:
        return {}
    y = np.asarray(labels, float)
    x, _ = design(drafts, model.mix, model.terms, model.index)
    names, units = np.unique(matches, return_inverse=True)
    if len(names) < 2:
        return {}
    rng = np.random.default_rng(seed)
    columns = np.asarray([model.index[k] for k in keys], dtype=np.intp)
    samples = np.empty((draws, len(keys)))
    for i in range(draws):
        counts = np.bincount(rng.integers(len(names), size=len(names)), minlength=len(names))
        theta = _solve(x, y, counts[units], model.theta)
        samples[i] = theta[columns]
    samples *= np.asarray([SCALE[k[0]] for k in keys])
    return {key: samples[:, i] for i, key in enumerate(keys)}


def interval(values):
    if values is None:
        return None, None
    a, b = np.quantile(values, (.05, .95))
    return float(a), float(b)


def labels_for(games):
    return [int(g.winner == 0) for g in games]
