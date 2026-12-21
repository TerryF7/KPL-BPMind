"""KPL-Dataset v0.3.0 的赛事适用范围。比赛服补丁未知，不按年份推断赛制。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .rules import CURRENT_BANS


@dataclass(frozen=True)
class Competition:
    league: str
    bans: int
    global_bp: bool
    evaluation: Literal["development", "holdout"] | None = None


# 2026 年 KPL 春季赛、夏季赛、年度总决赛。规则来源见 rules.py。
# 只有复核过的常规 BP 才用于近期证据。评估范围独立冻结，新增参考赛事不会自动进入评估。
COMPETITIONS = (
    Competition("20260001", 10, True, "development"),
    Competition("20260003", 10, True, "development"),
    Competition("20260004", 10, True, "holdout"),
)
REFERENCE_LEAGUES = tuple(c.league for c in COMPETITIONS if c.global_bp and c.bans == CURRENT_BANS)
EVALUATION_LEAGUES = tuple(c.league for c in COMPETITIONS if c.evaluation)
EVALUATION_HOLDOUT, = (c.league for c in COMPETITIONS if c.evaluation == "holdout")
MAX_DAYS = 365

# 发布库在下列赛段存在同队跨局复用。从第二局起不假定全局池，
# 不根据本局的实际 Pick 倒推决策时的可选池。历史 8/10 禁单独按逐局记录校验。
UNCERTAIN_POOLS = frozenset({
    ("20220003", "常规赛", 3),
    ("20250004", "单败淘汰赛", 5),
    ("20250004", "单败淘汰赛", 7),
    ("20260002", "单败淘汰赛", 5),
    ("20260002", "单败淘汰赛", 7),  # 2026043002 连续禁用对手首局已选的 519。
})
