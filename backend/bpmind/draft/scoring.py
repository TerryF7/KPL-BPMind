"""候选计分。只返回方案、分数和关联英雄，展示文字由 decision 生成。"""

from bisect import insort
from collections import Counter
from itertools import combinations, product
from math import prod, sqrt
from typing import NamedTuple

from kpl_core.rules import TURNS, WINDOWS

from ..history.advice import Season
from ..schemas import Context, Side
from .double import DoublePreference, alternatives
from .lanes import Gaps, contested, double_pick, fitted_options

ALLY_WEIGHT = .08
OPPONENT_WEIGHT = .06
MASTERY_WEIGHT = .05
# 同队共现、后选交手的平滑比值均不超过 1，分路熟悉度也不超过 1。
MAX_PICK_MULTIPLIER = 1 + (ALLY_WEIGHT + OPPONENT_WEIGHT) + MASTERY_WEIGHT


class Candidate(NamedTuple):
    score: float
    ids: tuple[str, ...]
    lanes: tuple[str, ...]
    # 二轮禁用可能拆散对方搭档，或保护己方已选英雄。
    partner: str | None
    protected: str | None

    def sort_key(self):
        return -self.score, self.ids


def next_pick_side(position: Context) -> Side | None:
    # 连选只判断整轮结束后的选人权，第 10 手之后隔着第二轮 Ban。
    end = next(window[-1] for window in WINDOWS if position.turn in window)
    return next(("blue" if camp == 1 else "red" for camp, kind in TURNS[end:] if kind == "pick"), None)


def _heat(row, picking, effective=None):
    # 区分高禁低选与实际频繁登场。沿用同轮偏好的 12 局平滑量，少量出场不放大。
    bp = row.get("weightedBpRate", 0)
    if effective is None:
        effective = row.get("picks", 0) + (0 if picking else row.get("bans", 0))
    confidence = effective / (effective + 12)
    return bp + row.get("weightedPickRate", 0) * confidence if picking else bp * confidence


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


def _context_factor(data: Season, hero: str, allies, enemies):
    """对已确认阵容分别计算平滑共现比，避免选人越多乘数越大。"""
    def ratio(other, friendly):
        # 同队约占一半，异队且后选约占四分之一。只作频次基准，不表示因果克制。
        expected = data.picks[hero] * data.picks[other] / ((2 if friendly else 4) * data.mass)
        observed = data.allies[tuple(sorted((hero, other)))] if friendly else data.versus[hero, other]
        return (observed + 4) / (expected + 4)

    own = prod(ratio(a, True) for a in allies) ** (1 / len(allies)) if allies else 1
    opposing = prod(ratio(e, False) for e in enemies) ** (1 / len(enemies)) if enemies else 1
    return own * opposing


def _pick_scorer(data, heroes, friendly, enemy):
    # 同一局面中，候选与已选英雄的关系只算一次。双选另计两名候选间的共现。
    def edge(key):
        return (2 * data.wins[key] - data.versus[key]) / (data.versus[key] + 12)

    allies = {h: sum(_lift(data, tuple(sorted((h, p)))) for p in friendly) for h in heroes}
    foes = {h: sum(edge((h, p)) for p in enemy) for h in heroes}

    def score(ids):
        if len(ids) == 2:
            a, b = ids
            ally = (allies[a] + allies[b] + _lift(data, ids)) / (2 * len(friendly) + 1)
            vs = (foes[a] + foes[b]) / (2 * len(enemy)) if enemy else 0
        else:
            ally = allies[ids[0]] / len(friendly) if friendly else 0
            vs = foes[ids[0]] / len(enemy) if enemy else 0
        return ALLY_WEIGHT * ally + OPPONENT_WEIGHT * vs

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
        self.double = None
        self.lane_strengths = {}
        if choices and data and data.mass and double_pick(position) and data.windows[choices["round"]]:
            self.double = DoublePreference(data, choices["round"], self.team, self.enemies)
            for hero in position.legal_heroes:
                if hero.lanes and hero.id in self.rows:
                    h = hero.id
                    context = _context_factor(data, h, self.allies, self.enemies)
                    base = self.strengths[h]
                    for lane in hero.lanes if self.double.late else hero.lanes[:1]:
                        score = base * self.double.hero_factor(
                            h, lane, self.mastery[h, lane], self.rows[h]["turn"], context)
                        if lane == hero.lanes[0]:
                            self.strengths[h] = score
                        else:
                            self.lane_strengths[h, lane] = score

    def strength(self, hero, lane):
        return self.lane_strengths.get((hero, lane), self.strengths[hero])

    def _strength(self, hero: str, default: float) -> float:
        row = self.rows.get(hero, {})
        prior = row.get("role", row.get("turn", default))
        samples = self.data.heat_samples.get((self.position.kind, hero)) if self.data and row else None
        heat = _heat(row, self.picking, samples)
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

    def _top(self, gaps: Gaps, count: int) -> list[Candidate]:
        """保留按分数降序、同分按 ID 升序排列的短名单。末位分数是后续候选的入围下限。"""
        if count <= 0:
            return []
        data = self.data
        pick_score = (_pick_scorer(data, self.strengths, self.allies, self.enemies)
                      if self.picking and data and data.mass else None)
        familiarity = {key: value / (value + 6) for key, value in self.mastery.items()}
        ranked: list[Candidate] = []
        cutoff = 0.0
        for assignment, fit in fitted_options(self.position, gaps):
            hero, first = assignment[0]
            a = hero.id
            if len(assignment) == 2:
                other, second = assignment[1]
                b = other.id
                ids = a, b
                key = ids if a < b else (b, a)
                joint = self.double.pair_factor(key) if self.double and a in self.rows and b in self.rows else 1
                if self.lane_strengths:
                    strength = self.strength(a, first) * self.strength(b, second)
                else:
                    strength = self.strengths[a] * self.strengths[b]
                base = sqrt(strength * joint) * fit
                # 组合与分路系数已计入。即使剩余加成取满也无法入围时才跳过，平分仍比较 ID。
                if base * MAX_PICK_MULTIPLIER < cutoff:
                    continue
                lanes = first, second
                known = (familiarity.get((a, first), 0) + familiarity.get((b, second), 0)) / 2
            else:
                ids = key = (a,)
                lanes = (first,)
                base = self.strengths[a] * fit
                known = familiarity.get((a, first), 0)
            partner = protected = None
            relations = 0
            if pick_score:
                relations = pick_score(key)
            elif self.targeted_ban and data and data.mass:
                relations, partner, protected = _ban_signals(data, ids[0], lanes[0], self.allies, self.enemies)
            score = base * (1 + relations + MASTERY_WEIGHT * known)
            if len(ranked) == count and (score < cutoff or (score == cutoff and ids >= ranked[-1].ids)):
                continue
            candidate = Candidate(score, ids, lanes, partner, protected)
            insort(ranked, candidate, key=Candidate.sort_key)
            if len(ranked) > count:
                ranked.pop()
            if len(ranked) == count:
                cutoff = ranked[-1].score
        return ranked

    def best(self, gaps: Gaps, limit: int) -> list[Candidate]:
        # 仅在滚动窗口双选中扩大备选范围，最终仍只交付 limit 组。
        count = max(12, limit) if self.double else limit
        ranked = self._top(gaps, count)
        if not self.double:
            return ranked
        selected = alternatives(ranked, limit, late=self.double.late)
        return self.double.prioritize(selected)

    def pick_links(self, ids):
        """按评分使用的共现强度和交手样本选出展示对象，只为入选方案计算。"""
        if not self.data:
            return None, None
        allies = [tuple(sorted(pair)) for pair in (*product(ids, self.allies), *combinations(ids, 2))]
        partner = max(allies, key=lambda key: abs(_lift(self.data, key)), default=None)
        opponent = max(product(ids, self.enemies), key=self.data.versus.__getitem__, default=None)
        return partner, opponent
