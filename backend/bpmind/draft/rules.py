"""KPL 普通局手序、双选窗口和形态占用。巅峰对决由调用方单独处理。"""

import json
from itertools import groupby
from pathlib import Path

# 2026 KPL 赛事规则（2026-01-14 发布，6 月版）第 6 节。
# https://pvp.qq.com/web201706/newsdetail.shtml?tid=792782
# 历史 8 禁手序取自 KPL-Dataset v0.3.0 的逐手记录，按实际禁用位数选择。
_SCHEDULE = json.loads(Path(__file__).with_name("schedule.json").read_text(encoding="utf-8"))
_YUANLIU = frozenset(_SCHEDULE["yuanliuIds"])


def _pattern(*, legacy=False):
    return tuple((camp, phase["kind"]) for phase in _SCHEDULE["phases"]
                 for camp in (phase.get("legacyOrder", phase["order"]) if legacy else phase["order"]))


def _windows(pattern):
    return tuple(tuple(i for i, _ in group) for _, group in groupby(
        enumerate(pattern, 1), key=lambda entry: entry[1],
    ))


TURNS = _pattern()
CURRENT_BANS = sum(kind == "ban" for _, kind in TURNS)
_PATTERNS = {8: _pattern(legacy=True), CURRENT_BANS: TURNS}
_WINDOWS = {size: _windows(pattern) for size, pattern in _PATTERNS.items()}
WINDOWS = _WINDOWS[CURRENT_BANS]


def blocked_by_pick(hero_id: str) -> frozenset[str]:
    return _YUANLIU if hero_id in _YUANLIU else frozenset({hero_id})


def checked_rounds(actions, ban_slots):
    """校验按轮次排序的来源记录。空禁保留轮次，双选内部不推断先后。"""
    pattern = _PATTERNS.get(ban_slots)
    if pattern is None or len(actions) != len(pattern):
        raise ValueError("BP 手数不符")
    occupied = set()
    for number, window in enumerate(_WINDOWS[ban_slots], 1):
        lo, hi = window[0], window[-1]
        camp, kind = pattern[lo - 1]
        rows = actions[lo - 1:hi]
        for row in rows:
            actual = row["turn_number"], row["order_min"], row["order_max"], row["camp"], row["action"]
            if actual != (number, lo, hi, camp, kind):
                raise ValueError(f"第 {number} 轮次序不符")
            hero, name = row["hero_id"], row["hero_name"]
            if kind == "ban" and hero is None and not name:
                continue
            if not hero or not name or hero in occupied:
                raise ValueError(f"英雄缺失或重复 {hero}")
            occupied.update(blocked_by_pick(hero) if kind == "pick" else {hero})
        yield number, camp, kind, rows
