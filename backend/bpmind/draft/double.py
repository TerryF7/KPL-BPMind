"""年度双选的局面偏好。分路、形态和可选资格由候选生成器先行核对。"""

from math import prod, sqrt

from kpl_core.rules import WINDOWS

from ..history.advice import Season

# 二轮禁用后的三个选人窗口，同一双选内不猜测先后。
LATE_WINDOWS = tuple(n for n, turns in enumerate(WINDOWS, 1) if turns[0] >= 17)
ALTERNATIVE_FLOOR = .92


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
        late = (hits + 1) / (available + 10)
        # 与原同轮偏好取几何平均，分路样本加 5 避免少量出场被完全压低。
        return sqrt(late / prior) * (lane_picks + 5) / (data.mass + 10)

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


def alternatives(ranked, limit):
    """保留第一组。备选只有在分数接近时才能用更多新英雄换掉重复搭档。"""
    chosen, used = [], set()
    pending = list(ranked)
    while pending and len(chosen) < limit:
        best = pending[0]
        floor = best.score * ALTERNATIVE_FLOOR
        overlap = len(used.intersection(best.ids))
        for candidate in pending[1:]:
            if not overlap or candidate.score < floor:
                break
            common = len(used.intersection(candidate.ids))
            if common < overlap:
                best, overlap = candidate, common
        chosen.append(best)
        used.update(best.ids)
        pending.remove(best)
    return chosen
