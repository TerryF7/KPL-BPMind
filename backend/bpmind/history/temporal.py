"""BP 历史证据的时效策略。时间等级与样本充足度分别计算。"""

from dataclasses import dataclass
from datetime import date
from math import fsum

from kpl_core.competitions import MAX_DAYS

HALF_LIFE = 90
WINDOWS = {30: "S", 90: "A", 180: "B", MAX_DAYS: "C"}
MIN_MASS = 3
MIN_KNOWN_GAMES = 60
DRAFT_WINDOWS = (90, 180, MAX_DAYS)


def weight(day: date, before: date, half_life: int | None = HALF_LIFE) -> float:
    return 2 ** (-(before - day).days / half_life) if half_life else 1.0


# 滚动快照中同一天会反复出现。索引 0 不允许进入证据。
_WEIGHTS = (0.0, *(2 ** (-age / HALF_LIFE) for age in range(1, MAX_DAYS + 1)))


@dataclass(frozen=True, slots=True)
class Support:
    days: int
    tier: str
    games: int
    mass: float
    effective: float
    latest: int

    @property
    def reliable(self) -> bool:
        return self.mass >= MIN_MASS and self.tier != "C"

    def summary(self) -> dict:
        return dict(windowDays=self.days, evidenceTier=self.tier, latestMatchDaysAgo=self.latest,
                    windowGames=self.games, weightedGames=round(self.mass, 3),
                    effectiveGames=round(self.effective, 2), sufficient=self.mass >= MIN_MASS)


def label(row: dict) -> str:
    if not row.get("evidenceTier"):
        return ""
    weak = not row["sufficient"] or row["evidenceTier"] == "C"
    return f"时效 {row['evidenceTier']}" + ("（仅供参考）" if weak else "")


def effective_games(ages: list[int]) -> float:
    """用与频率相同的完整窗口计算 Kish 有效样本量。"""
    if not ages:
        return 0.0
    if min(ages) < 1 or max(ages) > MAX_DAYS:
        raise ValueError("证据超出决策日前的滚动窗口")
    return _effective([_WEIGHTS[a] for a in ages])


def _effective(weights: list[float]) -> float:
    return fsum(weights) ** 2 / fsum(w * w for w in weights)


def support(ages: list[int]) -> Support | None:
    """取满足加权门槛的最短窗口。四档都不足时保留实际来源等级并标为不足。"""
    if not ages:
        return None
    latest, oldest = min(ages), max(ages)
    if latest < 1 or oldest > MAX_DAYS:
        raise ValueError("证据超出决策日前的滚动窗口")
    for days, tier in WINDOWS.items():
        if latest > days:
            continue
        weights = [_WEIGHTS[a] for a in ages if a <= days]
        mass = fsum(weights)
        if mass >= MIN_MASS or oldest <= days:
            # Kish 有效样本量衡量权重的集中程度，不能替代加权局数。
            return Support(days, tier, len(weights), mass, _effective(weights), latest)
    raise AssertionError("证据未落入任何时间窗口")
