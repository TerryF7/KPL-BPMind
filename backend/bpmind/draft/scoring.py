"""候选计分。只返回方案、分数和关联英雄，展示文字由 decision 生成。"""

from collections import Counter
from collections.abc import Iterator
from heapq import nsmallest
from itertools import combinations, product
from typing import NamedTuple

from kpl_core.rules import TURNS, WINDOWS

from ..history.advice import Season
from ..schemas import Context, Side
from .lanes import Gaps, contested, fitted_options


class Candidate(NamedTuple):
    score: float
    ids: tuple[str, ...]
    lanes: tuple[str, ...]
    # 二轮禁用可能拆散对方搭档，或保护己方已选英雄。
    partner: str | None
    protected: str | None


def next_pick_side(position: Context) -> Side | None:
    # 连选只判断整轮结束后的选人权，第 10 手之后隔着第二轮 Ban。
    end = next(window[-1] for window in WINDOWS if position.turn in window)
    return next(("blue" if camp == 1 else "red" for camp, kind in TURNS[end:] if kind == "pick"), None)


def _heat(row, picking):
    # 区分高禁低选与实际频繁登场。沿用同轮偏好的 12 局平滑量，少量出场不放大。
    picks = row.get("picks", 0)
    bp = row.get("weightedBpRate", 0)
    if not picking:
        samples = picks + row.get("bans", 0)
        return bp * samples / (samples + 12)
    return bp + row.get("weightedPickRate", 0) * picks / (picks + 12)


def _ban_signals(data: Season, hero, lane, opponents, own):
    """只在候选能补的那一路找最有依据的搭档和反制线索，不能反向引用。"""
    stats = data.by_lane.get((hero, lane))
    if not stats:
        return 0, None, None

    def lift(partner):
        expected = stats.picks * data.picks[partner] / (2 * data.mass)
        return (stats.allies[partner] - expected) / (stats.allies[partner] + expected + 8)

    def edge(target):
        return (2 * stats.wins[target] - stats.versus[target]) / (stats.versus[target] + 12)

    partner = max((p for p in opponents if stats.together[p] >= 5 and lift(p) > 0),
                  key=lift, default=None)
    target = max((p for p in own if stats.meetings[p] >= 5 and 2 * stats.victories[p] > stats.meetings[p]
                  and edge(p) > 0), key=edge, default=None)
    bonus = .2 * ((lift(partner) if partner else 0) + (edge(target) if target else 0))
    return bonus, partner, target


def _lift(data, key):
    expected = data.picks[key[0]] * data.picks[key[1]] / (2 * data.mass)
    return (data.allies[key] - expected) / (data.allies[key] + expected + 8)


def _pick_scorer(data, heroes, friendly, enemy):
    # 同一局面中，候选与已选英雄的关系只算一次。双选另计两名候选间的共现。
    def edge(key):
        return (2 * data.wins[key] - data.versus[key]) / (data.versus[key] + 12)

    allies = {h: tuple(_lift(data, tuple(sorted((h, p)))) for p in friendly) for h in heroes}
    foes = {h: tuple(edge((h, p)) for p in enemy) for h in heroes}

    def score(ids):
        synergy, counter = allies[ids[0]], foes[ids[0]]
        if len(ids) == 2:
            synergy += allies[ids[1]] + (_lift(data, tuple(sorted(ids))),)
            counter += foes[ids[1]]
        ally = sum(synergy) / len(synergy) if synergy else 0
        vs = sum(counter) / len(counter) if counter else 0
        return .08 * ally + .06 * vs

    return score


class Ranking:
    """同一手的候选共用选人权、偏好和已选阵容。禁用时按目标队伍计算。"""

    def __init__(self, position: Context, side: Side, data: Season | None, choices: dict | None):
        self.position = position
        self.data = data
        self.picking = position.kind == "pick"
        self.targeted_ban = not self.picking and position.turn > 10
        next_pick = next_pick_side(position)
        self.can_reserve = not self.picking and next_pick == position.side
        can_deny = self.picking and next_pick is not None and next_pick != position.side
        self.disputed = contested(position) if self.can_reserve or can_deny else set()

        self.team = position.blue_team_id if side == "blue" else position.red_team_id
        self.mastery = Counter()
        if data and self.team:
            for (hero, lane, _), value in data.mastery.get(self.team, {}).items():
                self.mastery[hero, lane] += value
        self.allies = [a.hero_id for a in position.history if a.kind == "pick" and a.side == side]
        self.enemies = [a.hero_id for a in position.history if a.kind == "pick" and a.side != side]
        self.rows = {row["heroId"]: row for row in choices["rows"]} if choices else {}
        default = .00001 if choices else 1
        self.strengths = {h.id: self._strength(h.id, default) for h in position.legal_heroes if h.lanes}

    def _strength(self, hero: str, default: float) -> float:
        row = self.rows.get(hero, {})
        prior = row.get("role", row.get("turn", default))
        heat = _heat(row, self.picking)
        multiplier = 1 + heat if self.position.turn <= 10 else 1
        if not self.picking:
            # 看实际放出后被首选的频率。常被禁不等于值得我方留抢。
            priority = row.get("nextPickChosen", 0) / (row.get("nextPickAvailable", 0) + 12)
            if not self.can_reserve:
                multiplier *= 1 + .1 * priority
            elif hero in self.disputed:
                multiplier *= 1 - .1 * priority
        elif hero in self.disputed:
            multiplier *= 1 + .1 * heat
        return prior * multiplier

    def _candidates(self, gaps: Gaps) -> Iterator[Candidate]:
        data = self.data
        pick_score = (_pick_scorer(data, self.strengths, self.allies, self.enemies)
                      if self.picking and data and data.mass else None)
        familiarity = {key: value / (value + 6) for key, value in self.mastery.items()}
        for assignment, fit in fitted_options(self.position, gaps):
            ids = tuple(h.id for h, _ in assignment)
            lanes = tuple(lane for _, lane in assignment)
            partner = protected = None
            relations = 0
            if pick_score:
                relations = pick_score(ids)
            elif self.targeted_ban and data and data.mass:
                relations, partner, protected = _ban_signals(data, ids[0], lanes[0], self.allies, self.enemies)
            # 英雄偏好取几何平均，队伍熟悉度取算术平均。
            strength, known = 1.0, 0.0
            for hero, lane in assignment:
                strength *= self.strengths[hero.id]
                known += familiarity.get((hero.id, lane), 0)
            base = strength ** (1 / len(ids))
            score = base * fit * (1 + relations + .05 * (known / len(ids)))
            yield Candidate(score, ids, lanes, partner, protected)

    def best(self, gaps: Gaps, limit: int) -> list[Candidate]:
        return nsmallest(limit, self._candidates(gaps), key=lambda c: (-c.score, c.ids))

    def pick_links(self, ids):
        """按评分使用的共现强度和交手样本选出展示对象，只为入选方案计算。"""
        if not self.data:
            return None, None
        allies = [tuple(sorted(pair)) for pair in (*product(ids, self.allies), *combinations(ids, 2))]
        partner = max(allies, key=lambda key: abs(_lift(self.data, key)), default=None)
        opponent = max(product(ids, self.enemies), key=self.data.versus.__getitem__, default=None)
        return partner, opponent
