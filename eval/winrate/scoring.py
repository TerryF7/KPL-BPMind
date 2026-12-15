"""一次窗口拟合后再对齐目标标签，分别核对胜率、阵容信息与模拟推荐。"""

import numpy as np
from scipy.special import expit, logit

from analytics.models.draft_signal import Book
from analytics.models.outcome import TEAM, Club, Draft, fit, freeze, labels_for
from analytics.models.ratings import glicko
from analytics.models.strength import FIVE, HIERARCHY, PLAYERS, Fixture, Prior, Strength
from analytics.teams.strength import elo

from .schedule import cutoff, eligible, metadata


def pregame(reference, target, first):
    past = [freeze(g) for g in reference]
    fixtures = [Fixture.before(g) for g in target]
    # 旧基线不读取 picks。原样保留 Phase 6 的正则尺度及半温度预测。
    test = [Draft(*(Club(team, (), ()) for team in f.teams)) for f in fixtures]
    bt = fit(past, labels_for(reference), TEAM)
    probabilities = {
        "even": np.full(len(test), .5), "elo": elo(reference, test),
        "bt": expit(.5 * logit(bt.predict(test))),
        "glicko": list(glicko(reference, fixtures, first)),
    }
    for name, prior in (("fast", Prior(14)), ("medium", Prior(45)), ("slow", Prior(90)), ("dynamic", Prior()),
                        ("lineup", FIVE), ("players", PLAYERS), ("hierarchy", HIERARCHY)):
        posterior = Strength.fit(reference, first, prior).project(fixtures)
        probabilities[name] = posterior.probability
        if name == "dynamic":
            # 只在同一分组体系、双方都有赛前材料时启用。作为敏感性对照单列。
            gap = np.array([f.tier_gap for f in fixtures])
            probabilities["tiers"] = np.where(gap, expit(logit(probabilities[name]) + .20 * gap),
                                               probabilities[name])
        if name == "players":
            probabilities["map"] = expit(posterior.mean)
            bounds = posterior.interval()
    return probabilities, bounds


def score(window):
    first = cutoff(window)
    reference, target = map(eligible, (window.reference, window.target))
    if not reference or not target:
        return
    probs, (lo, hi) = pregame(reference, target, first)
    book = Book.fit(window.reference, first, window.league)
    increments = book.evaluate(list(map(Fixture.before, target)),
                               [tuple(s.picks for s in g.teams) for g in target])
    for name, delta in increments.items():
        probs[name] = expit(logit(probs["players"]) + delta)
    seen = {(g.league[:4], s.id, s.roster) for g in reference for s in g.teams if s.known}
    for i, game in enumerate(target):
        yield {**metadata(window, game, seen), "outcome": int(game.winner == 0),
               "player_low": lo[i], "player_high": hi[i],
               **{model: p[i] for model, p in probs.items()}}
