"""年度双选的局面偏好。分路、形态和可选资格由候选生成器先行核对。"""

from itertools import combinations
from math import prod, sqrt

from kpl_core.rules import WINDOWS

from ..history.advice import Season
from .late import COLD_GAMES

# 二轮禁用后的三个选人窗口，同一双选内不猜测先后。
LATE_WINDOWS = tuple(n for n, turns in enumerate(WINDOWS, 1) if turns[0] >= 17)
ALTERNATIVE_FLOOR = .92
LATE_BACKUP_FLOOR = .80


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

    def _finish(self, hero, lane, lane_picks, prior, previous):
        """末两路同时锁定，结合二轮放出后的选用频率和实际分路样本。"""
        data = self.data
        hits = sum(data.chosen[n, hero] for n in LATE_WINDOWS)
        available = sum(data.windows[n] - data.blocked[n, hero] for n in LATE_WINDOWS)
        mass = data.mass
        if previous and data.games < COLD_GAMES:
            # 上季相当于至多 12 局，随当年样本增加衰减到零。只影响计分。
            extra = 12 * (1 - data.games / COLD_GAMES)
            old_hits = sum(previous.chosen[n, hero] for n in LATE_WINDOWS)
            old_open = sum(previous.windows[n] - previous.blocked[n, hero] for n in LATE_WINDOWS)
            hits += extra * (old_hits + 1) / (old_open + 10)
            available += extra
            old_lane = previous.by_lane.get((hero, lane))
            lane_picks += extra * (old_lane.picks if old_lane else 0) / previous.mass
            mass += extra
        late = (hits + 1) / (available + 10)
        # 与原同轮偏好取几何平均，分路样本加 5 避免少量出场被完全压低。
        return sqrt(late / prior) * (lane_picks + 5) / (mass + 10)

    def hero_factor(self, hero, lane, mastery, prior, context, previous=None):
        stats = self.data.by_lane.get((hero, lane))
        lane_picks = stats.picks if stats else 0
        team = (mastery + 3) / (lane_picks * self.share + 3) if self.share else 1
        # 首轮更看重与已选阵容的联系。第 18 手优先考虑锁阵后的分路使用记录。
        if self.late:
            stage = self._finish(hero, lane, lane_picks, prior, previous)
        else:
            stage = sqrt(context) if self.targets else 1
        return context * stage * sqrt(team * self._response(hero))

    def pair_factor(self, pair):
        joint = self.joint.get(pair, 1)
        # 首轮优先保留同手次的固定搭档，末轮还要兼顾补齐剩下的两个位置。
        factor = joint if self.late else joint * joint
        return factor * sqrt(self.team_pairs.get(pair, 1))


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

    return [first, *max(combinations(pool, 2), key=utility)]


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
