"""2026 KPL 普通局禁选手序和形态占用。"""

# 2026 KPL 赛事规则（2026-01-14 发布，6 月版）第 6 节。
# https://pvp.qq.com/web201706/newsdetail.shtml?tid=792782
TURNS: tuple[tuple[int, str], ...] = tuple(
    (int(camp), kind)
    for kind, camps in (("ban", "1212"), ("pick", "122112"), ("ban", "212121"), ("pick", "2112"))
    for camp in camps
)
_YUANLIU = frozenset({"581", "582", "583", "584", "585"})


def blocked_by_pick(hero_id: str) -> frozenset[str]:
    return _YUANLIU if hero_id in _YUANLIU else frozenset({hero_id})
