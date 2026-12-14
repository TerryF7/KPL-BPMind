"""锁阵预测。把赛前因素和阵容项分开，所有强度均从指定的早期比赛重新估计。"""

from collections import Counter
from dataclasses import dataclass
from datetime import timedelta
from itertools import groupby

import numpy as np
from scipy.optimize import linear_sum_assignment
from scipy.sparse import csr_matrix, hstack

from .interaction import Basis, Pairs, embedding, incidence
from .outcome import _solve, labels_for
from .strength import PLAYERS, Fixture, design, training_window, weights

_PAIRS = np.triu_indices(5, k=1)


def encode(index, picks):
    if len(picks) != 2 or any(len(side) != 5 for side in picks) or len(set(picks[0]+picks[1])) != 10:
        raise ValueError("锁阵预测需双方各五名不同英雄")
    return [[index.get(h, 0) for h in side] for side in picks]


def appearances(counts, fixture, index):
    """只用同赛季、同队、同名的过往出场，返回两张选手 × 英雄矩阵。"""
    tables = []
    for team, group in zip(fixture.teams, fixture.rosters, strict=True):
        matrix = np.zeros((5, len(index)+1))
        for i, name in enumerate(group):
            for hero, n in counts.get((fixture.season, team, name), {}).items():
                if hero in index:
                    matrix[i, index[hero]] = np.log1p(n)
        tables.append(matrix)
    return tables


def assignment(matrix):
    rows, cols = linear_sum_assignment(matrix, maximize=True)
    return matrix[rows, cols].mean()


def history(games):
    """逐日重建训练时的经验。当天后续局也不看当天赛果或出场分配。"""
    counts, prior = {}, {}
    ordered = sorted(games, key=lambda g: g.end)
    ready = 0
    for day, rows in groupby(sorted(games, key=lambda g: g.day), key=lambda g: g.day):
        while ready < len(ordered) and ordered[ready].end[:10] < day:
            update(counts, ordered[ready])
            ready += 1
        for g in rows:
            values = []
            for s in g.teams:
                if not s.known:
                    values.append(0.)
                    continue
                past = [counts.get((g.league[:4], s.id, name), {}) for name in s.roster]
                heroes = s.picks
                freq = np.log1p([[p.get(h, 0) for h in heroes] for p in past])
                values.append(assignment(freq))
            prior[g.id] = values[0] - values[1]
    for g in ordered[ready:]:
        update(counts, g)
    return np.array([prior[g.id] for g in games]), counts


def update(counts, g):
    for s in g.teams:
        if s.known:
            for p in s.lineup:
                key = (g.league[:4], s.id, p.name)
                counts.setdefault(key, Counter())[p.hero] += 1


@dataclass
class Effect:
    single: np.ndarray
    experience: float = 0.
    ally: np.ndarray | None = None
    enemy: np.ndarray | None = None

    def values(self, cards, mastery):
        """输入只有英雄集合与由过去出场估出的匹配值，输出蓝方 log-odds 增量。"""
        a, b = cards[:, 0], cards[:, 1]
        delta = self.single[a].sum(1) - self.single[b].sum(1) + self.experience * mastery
        if self.ally is not None:
            i, j = _PAIRS
            delta += self.ally[a[:, i], a[:, j]].sum(1) - self.ally[b[:, i], b[:, j]].sum(1)
            delta += self.enemy[a[:, :, None], b[:, None, :]].sum((1, 2))
        return delta


def _fit_effects(games, cards, teams, w, experience, *, basis):
    """联合拟合时控制双方实力。预测时只取阵容项，不二次加上战队分。"""
    x, _, _ = design(PLAYERS.terms(Fixture.before(g)) for g in games)
    y = np.asarray(labels_for(games))
    width = teams.shape[2]
    single = (teams[:, 0] - teams[:, 1]) * .12
    base = hstack((x, csr_matrix(single)), format="csr")
    theta = _solve(base, y, w)
    result = {"hero": Effect(theta[-width:] * .12)}
    mat = hstack((base, csr_matrix(.24 * experience[:, None])), format="csr")
    direct = Pairs(width)
    for key, method, source in (("mastery", None, None), ("pairs", direct, cards),
                                ("latent", basis, teams)):
        full = mat if method is None else hstack((mat, method.design(source)), format="csr")
        theta = _solve(full, y, w)
        main = theta[x.shape[1]:mat.shape[1]]
        matrices = method.decode(theta[mat.shape[1]:]) if method else ()
        result[key] = Effect(.12*main[:-1], .24*main[-1], *matrices)
    return result


def priority(games, cutoff, index):
    """独立热度对照，所有队伍按普通局计 BP。未见英雄回到已选英雄的平均热度。"""
    recent = weights(games, cutoff, 21)
    total = np.zeros(len(index)+1)
    chosen = np.zeros_like(total)
    for game, w in zip(games, recent, strict=True):
        for turn in game.turns:
            for hero in turn.heroes:
                col = index[hero]
                total[col] += w
                if turn.kind == "pick":
                    chosen[col] += w
    values = np.log1p(total)
    values -= np.average(values, weights=chosen)
    values[0] = 0
    return Effect(.04 * values)


@dataclass
class Book:
    index: dict
    counts: dict
    effects: dict[str, Effect]

    @classmethod
    def fit(cls, reference, cutoff, league, *, version=None):
        """可选的赛事版本须在决策时已知。未知时只用时间和赛事边界作代理。"""
        games = training_window(reference, cutoff)
        index = {h: i for i, h in enumerate(sorted({h for g in games for t in g.turns for h in t.heroes}), 1)}
        # 所有战队参与热度与共现基底，仅当场已有 KPL 身份的对局进入胜负回归。
        known = np.array([any(s.known for s in g.teams) for g in games])
        training = [g for g, ok in zip(games, known, strict=True) if ok]
        if not training:
            raise ValueError("胜负回归缺少 KPL 参考局")
        cards = np.array([encode(index, tuple(s.picks for s in g.teams)) for g in games])
        teams = incidence(cards, len(index)+1)
        exp, counts = history(training)
        broad = weights(games, cutoff, 135)
        slow = _fit_effects(training, cards[known], teams[known], broad[known], exp,
                            basis=Basis(embedding(teams, broad)))
        effects = {"broad" if name == "hero" else "broad_" + name: value for name, value in slow.items()}
        after = (cutoff - timedelta(days=84)).isoformat()
        keep = np.array([g.day >= after and (not version or version == g.version) for g in games])
        fit = keep & known
        if fit.any():
            recent = [g for g, ok in zip(games, fit, strict=True) if ok]
            # 仅历史强度与关系快衰减。遇到换届时弱化更早样本，选手经验另按赛季维护。
            w = weights(games, cutoff, 21) * np.array([1. if g.league == league else .35 for g in games])
            basis = Basis(embedding(teams[keep], w[keep]))
            effects.update(_fit_effects(recent, cards[fit], teams[fit], w[fit], exp[keep[known]], basis=basis))
        else:
            for name in ("hero", "mastery", "pairs", "latent"):
                effects[name] = Effect(np.zeros(len(index)+1))
        effects["priority"] = priority(games, cutoff, index)
        return cls(index, counts, effects)

    def evaluate(self, fixtures, picks):
        cards = np.array([encode(self.index, p) for p in picks])
        mastery = []
        for fixture, (a, b) in zip(fixtures, cards, strict=True):
            first, second = appearances(self.counts, fixture, self.index)
            mastery.append(assignment(first[:, a]) - assignment(second[:, b]))
        return {name: effect.values(cards, np.asarray(mastery)) for name, effect in self.effects.items()}
