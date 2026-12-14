"""Glicko-2 对照。更新公式和回归算例见 https://www.glicko.net/glicko/glicko2.pdf 。"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from itertools import groupby
from math import exp, log, pi, sqrt

from scipy.optimize import brentq
from scipy.special import expit

from .strength import training_window


def _g(phi):
    return 1 / sqrt(1 + 3 * phi**2 / pi**2)


@dataclass(frozen=True, slots=True)
class Rating:
    mu: float = 0.
    phi: float = 350 / 173.7178
    sigma: float = .06

    def idle(self, periods):
        if periods < 0:
            raise ValueError("不能向过去更新")
        return Rating(self.mu, sqrt(self.phi**2 + periods * self.sigma**2), self.sigma)

    def update(self, games, tau=.5):
        """同一评级期内所有对手均用更新前的状态。"""
        if not games:
            return self.idle(1)
        info = residual = 0.
        for other, outcome in games:
            g = _g(other.phi)
            p = expit(g * (self.mu - other.mu))
            info += g*g*p*(1-p)
            residual += g*(outcome-p)
        v = 1 / info
        change = v * residual
        a = log(self.sigma**2)

        def equation(x):
            t = exp(x)
            m = self.phi**2 + v + t
            return t * (change**2 - m) / (2*m*m) - (x-a) / tau**2

        if change**2 > self.phi**2 + v:
            b = log(change**2 - self.phi**2 - v)
        else:
            b = a - tau
            while equation(b) < 0:
                b -= tau
        sigma = exp(brentq(equation, min(a, b), max(a, b)) / 2)
        phi = 1 / sqrt(1 / (self.phi**2 + sigma**2) + info)
        return Rating(self.mu + phi**2 * residual, phi, sigma)


def glicko(games, fixtures, cutoff):
    """以完赛日为评级期。预测时对双方不确定性做对称衰减，不给非 KPL 队建个人档案。"""
    games = training_window(games, cutoff)
    states = {}

    def previous(team, day):
        if team not in states:
            return Rating()
        rating, last = states[team]
        return rating.idle((day - last).days - 1)

    for end, rows in groupby(sorted(games, key=lambda g: g.end), key=lambda g: g.end[:10]):
        day = date.fromisoformat(end)
        updates = defaultdict(list)
        for game in rows:
            teams = [s.id if s.known else None for s in game.teams]
            for i, team in enumerate(teams):
                if team:
                    updates[team].append((previous(teams[1-i], day), int(game.winner == i)))
        for team, results in updates.items():
            states[team] = previous(team, day).update(results), day
    for fixture in fixtures:
        a, b = (previous(t, cutoff) for t in fixture.teams)
        yield float(expit(_g(sqrt(a.phi**2 + b.phi**2)) * (a.mu - b.mu)))
