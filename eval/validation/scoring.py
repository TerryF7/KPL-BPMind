"""先用冻结的参考集拟合，随后才读取目标标签。每局内先等权聚合，保留逐局配对。"""

from collections import Counter, defaultdict
from dataclasses import dataclass

import numpy as np
from scipy.special import expit, logit

from analytics.decisions import replay
from analytics.models.choice import OTHER, PASS, Choice
from analytics.models.outcome import HERO, JOINT, ROSTER, SIDE, TEAM, fit, labels_for
from analytics.players.assignment import Assignment
from analytics.players.history import historical_drafts
from analytics.teams.strength import elo


@dataclass(frozen=True, slots=True)
class Score:
    game: str
    match: str
    league: str
    group: str
    field: str
    task: str
    model: str
    units: int
    loss: float
    brier: float
    probability: float | None = None
    outcome: int | None = None


def _row(g, *fields):
    divisions = {s.group for s in g.teams}
    group = "未知" if None in divisions else "×".join(sorted(divisions))
    population = ("other", "mixed", "kpl")[sum(s.known for s in g.teams)]
    return Score(g.id, g.match, g.league, group, population, *fields)


def multiclass(probabilities, labels):
    """双选对应随机一个名额的期望损失。两个标签既不排序也不按独立事件相乘。"""
    p = probabilities[labels]
    return float(-np.log(p).mean()), float(1 + probabilities @ probabilities - 2 * p.mean())


def _outcomes(window, train, test):
    def with_kpl(games, drafts):
        return [(g, d) for g, d in zip(games, drafts, strict=True) if d.blue.team or d.red.team]

    reference = with_kpl(window.reference, train)
    target = with_kpl(window.target, test)
    if not reference or not target:
        return
    history, train = zip(*reference)
    games, test = zip(*target)
    y = labels_for(history)
    estimates = {"even": np.full(len(test), .5), "elo": elo(history, test)}
    for name, terms in (
        ("side", SIDE), ("team", TEAM), ("roster", ROSTER), ("hero", HERO),
        ("experience", (*HERO, "experience")), ("ally", (*HERO, "ally")),
        ("opponent", (*HERO, "opponent")), ("joint", JOINT),
    ):
        estimates[name] = fit(train, y, terms).predict(test)
    # 开发集选定统一的 1/2 系数，保留原始五人组概率作过度自信对照。
    estimates["raw_roster"] = estimates["roster"]
    for name in list(estimates):
        if name not in ("even", "elo", "raw_roster"):
            estimates[name] = expit(.5 * logit(estimates[name]))
    for i, (g, actual) in enumerate(zip(games, labels_for(games), strict=True)):
        for name, probabilities in estimates.items():
            probability = float(probabilities[i])
            loss = -np.log(probability) if actual else -np.log1p(-probability)
            yield _row(g, "outcome", name, 1, float(loss), (actual - probability)**2, probability, actual)


def _assignment(g, draft, model, counts):
    rows = defaultdict(list)
    for side, club in zip(g.teams, (draft.blue, draft.red), strict=True):
        if not club.team:
            continue
        predictions = model.predict(club)
        label = model.label(club, {p.name: p.hero for p in side.lineup})
        counts["player_sides"] += 1
        counts["player_slots"] += len(side.lineup)
        counts["prior_player_hero"] += sum(bool(model.uses[club.team, p.name, p.hero]) for p in side.lineup)
        for name, p in predictions.items():
            rows[name].append(multiclass(p, [label]))
    for name, items in rows.items():
        yield _row(g, "assignment", name, len(items), *map(float, np.mean(items, axis=0)))


def _choices(game, model, counts):
    rows = defaultdict(list)
    for pos, actions in replay(game):
        if (pos.ban_slots, pos.number) not in model.frequencies:
            counts["different_format"] += 1
            continue
        predictions = model.predict(pos)
        labels = model.labels(pos, actions)
        counts[pos.kind + "_slots"] += len(labels)
        counts[pos.kind + "_unseen"] += labels.count(model.index[OTHER])
        counts["pass"] += labels.count(model.index[PASS])
        for name, p in predictions.items():
            rows[pos.kind, name].append(multiclass(p, labels))
    for (kind, name), items in rows.items():
        yield _row(game, kind, name, len(items), *map(float, np.mean(items, axis=0)))


def evaluate(window):
    train, test = historical_drafts(window.reference, window.target)
    assignments = Assignment(window.reference)
    choices = Choice(window.reference)
    counts = Counter()
    rows = list(_outcomes(window, train, test))
    seen = {(side.team, side.roster) for d in train for side in (d.blue, d.red) if side.team}
    for g, draft in zip(window.target, test, strict=True):
        counts["known_rosters"] += sum((c.team, c.roster) in seen for c in (draft.blue, draft.red))
        rows.extend(_assignment(g, draft, assignments, counts))
        rows.extend(_choices(g, choices, counts))
    return rows, dict(counts)
