"""兼容原有规则入口。手序、形态与轮次校验统一由 kpl_core 实现。"""

from kpl_core.rules import CURRENT_BANS, TURNS, WINDOWS, blocked_by_pick, checked_rounds

__all__ = ["CURRENT_BANS", "TURNS", "WINDOWS", "blocked_by_pick", "checked_rounds"]
