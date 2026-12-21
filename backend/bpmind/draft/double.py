"""滚动窗口双选的局面偏好。分路、形态和可选资格由候选生成器先行核对。"""

from itertools import combinations
from math import prod, sqrt

from kpl_core.rules import WINDOWS

from ..history.advice import Season

# 二轮禁用后的三个选人窗口，同一双选内不猜测先后。
LATE_WINDOWS = tuple(n for n, turns in enumerate(WINDOWS, 1) if turns[0] >= 17)
ALTERNATIVE_FLOOR = .92
LATE_BACKUP_FLOOR = .80
INDEPENDENT_BACKUP_FLOOR = .70
LEADER_FLOOR = .80


class DoublePreference:
    """同一局面复用窗口、战队和对手统计，平滑项把低频记录向中性收缩。"""

    def __init__(self, data: Season, window: int, team: str | None, enemies: list[str]):
        self.data = data
        self.window = window
        self.late = window in LATE_WINDOWS
        self.share = data.team_mass[team] / (2 * data.mass)
        self.team_pairs = data.team_factors(team)
        self.targets = [h for h in enemies if data.double_targets[window, h]]
        self.joint = data.double_factors(window)

    def _response(self, hero):
        """只比较同一轮中，敌方已经亮出目标后该英雄的出场与期望出场。"""
        if not self.targets:
            return 1.0
        data, n = self.data, self.window
        rate = data.chosen[n, hero] / data.windows[n]
        ratios = ((data.double_responses[n, hero, h] + 2) / (data.double_targets[n, h] * rate + 2)
                  for h in self.targets)
        return prod(ratios) ** (1 / len(self.targets))

    def _finish(self, hero, lane_picks, prior):
        """末两路同时锁定，结合二轮放出后的选用频率和实际分路样本。"""
        data = self.data
        hits = sum(data.chosen[n, hero] for n in LATE_WINDOWS)
        available = sum(data.windows[n] - data.blocked[n, hero] for n in LATE_WINDOWS)
        mass = data.mass
        late = (hits + 1) / (available + 10)
        # 与原同轮偏好取几何平均，分路样本加 5 避免少量出场被完全压低。
        return sqrt(late / prior) * (lane_picks + 5) / (mass + 10)

    def hero_factor(self, hero, lane, mastery, prior, context):
        stats = self.data.by_lane.get((hero, lane))
        lane_picks = stats.picks if stats else 0
        team = (mastery + 3) / (lane_picks * self.share + 3) if self.share else 1
        # 首轮更看重与已选阵容的联系。第 18 手优先考虑锁阵后的分路使用记录。
        if self.late:
            stage = self._finish(hero, lane_picks, prior)
        else:
            stage = sqrt(context) if self.targets else 1
        return context * stage * sqrt(team * self._response(hero))

    def pair_factor(self, pair):
        joint = self.joint.get(pair, 1)
        # 首轮优先保留同手次的固定搭档，末轮还要兼顾补齐剩下的两个位置。
        factor = joint if self.late else joint * joint
        return factor * sqrt(self.team_pairs.get(pair, 1))

    def prioritize(self, selected):
        """首轮只在入围且分数接近的组合里选首组。其余备选保持原顺序。"""
        if self.late or len(selected) < 2:
            return selected
        close = [c for c in selected if c.score >= selected[0].score * LEADER_FLOOR]
        if len(close) < 2 or any(not self.data.picks[h] for c in close for h in c.ids):
            return selected

        def priority(candidate):
            a, b = candidate.ids
            # 首轮热度已参与入围。按出场量收缩，低样本加 24，限制冷门组合的优势。
            picks = self.data.picks
            return candidate.score / ((picks[a] + 24) * (picks[b] + 24)) ** .25

        leader = max(close, key=priority)
        return [leader, *(c for c in selected if c is not leader)]


def _least_overlap(ranked, used):
    """按分数降序传入，重复人数相同时保留原顺序。"""
    floor = ranked[0].score * ALTERNATIVE_FLOOR
    return min((c for c in ranked if c.score >= floor), key=lambda c: len(used.intersection(c.ids)))


def _late_alternatives(ranked):
    """保留首选，联合比较两组备选的分数、覆盖人数和对同一英雄的依赖。"""
    first = ranked[0]
    reference = ranked[2].score
    pool = [c for c in ranked[1:] if c.score >= reference * LATE_BACKUP_FLOOR]

    def utility(pair):
        second, third = pair
        distinct = len(set(first.ids).union(second.ids, third.ids))
        shared = bool(set(first.ids).intersection(second.ids, third.ids))
        return second.score + third.score + reference * (.08 * distinct - .20 * shared)

    second, third = max(combinations(pool, 2), key=utility)
    shared = set(first.ids).intersection(second.ids, third.ids)
    if shared:
        # 三组都离不开同一人时，仅为第三组放宽门槛，优先保留得分最高的替代方案。
        floor = reference * INDEPENDENT_BACKUP_FLOOR
        third = next((c for c in ranked if c.score >= floor and shared.isdisjoint(c.ids)), third)
    return [first, second, third]


def alternatives(ranked, limit, *, late=False):
    """末期联合选择两组备选，其他双选沿用逐组筛选。"""
    if late and limit == 3 and len(ranked) >= 3:
        return _late_alternatives(ranked)
    chosen, used = [], set()
    pending = list(ranked)
    while pending and len(chosen) < limit:
        best = _least_overlap(pending, used) if chosen else pending[0]
        chosen.append(best)
        used.update(best.ids)
        pending.remove(best)
    return chosen
