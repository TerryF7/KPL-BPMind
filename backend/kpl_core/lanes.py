"""图鉴、模拟器与推荐共用决策日前的自然年普通局分路。"""

from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
from functools import lru_cache
from typing import TypedDict

from .competitions import REFERENCE_LEAGUES
from .dataset import connect

LANES = ("对抗路", "打野", "中路", "发育路", "游走")


class LaneStats(TypedDict):
    name: str
    games: int
    counts: dict[str, dict[str, int]]


class LaneSample(LaneStats):
    league: str


def match_lanes(db, before: date) -> LaneSample:
    # 同时检查赛事和系列赛的结束日期，不把尚未完赛的半届数据当作上一届。
    placeholders = ",".join("?" for _ in REFERENCE_LEAGUES)
    league = db.execute(f"""
        SELECT league_id, league_name, date(e.end_time) AS last_day
        FROM leagues e JOIN matches m USING (league_id)
        WHERE league_id IN ({placeholders}) AND date(e.end_time) < ?
        GROUP BY league_id
        HAVING count(*) = sum(CASE WHEN datetime(m.end_time) > datetime(m.start_time)
                                    AND date(m.end_time) < ? THEN 1 ELSE 0 END)
        ORDER BY last_day DESC, league_id DESC LIMIT 1
    """, (*REFERENCE_LEAGUES, before.isoformat(), before.isoformat())).fetchone()
    if not league:
        return {"league": "", "name": "", "games": 0, "counts": {}}
    league_id, name, _ = league
    return {"league": league_id, **_lane_stats(db, name, "league_id = ?", (league_id,))}


def annual_lanes(db, year: int, before: date) -> LaneStats:
    # 跨年赛事按系列赛实际开赛日归年，不能按赛事 ID 或名称归年。
    return _lane_stats(db, f"{year}年全年赛事", """
        date(start_time) >= ? AND date(start_time) < ?
        AND datetime(end_time) > datetime(start_time) AND date(end_time) < ?
    """, (date(year, 1, 1).isoformat(), date(year + 1, 1, 1).isoformat(), before.isoformat()))


def _lane_stats(db, name, condition, params) -> LaneStats:
    games = defaultdict(list)
    for game, camp, hero, lane in db.execute(f"""
        SELECT game_key, camp, hero_id, trim(position_name)
        FROM matches JOIN games USING (match_key) JOIN lineups USING (game_key)
        WHERE ({condition}) AND order_status = 'turn_ranges' AND win_camp IN (1, 2)
    """, params):
        games[game].append((camp, hero, lane))

    counts = defaultdict(Counter)
    expected = {(camp, lane) for camp in (1, 2) for lane in LANES}
    total = 0
    for rows in games.values():
        if (len(rows) != 10 or len({hero for _, hero, _ in rows if hero}) != 10
                or {(camp, lane) for camp, _, lane in rows} != expected):
            continue
        total += 1
        for _, hero, lane in rows:
            counts[hero][lane] += 1
    return {"name": name, "games": total, "counts": {
        hero: {lane: hits[lane] for lane in sorted(LANES, key=lambda role: -hits[role]) if hits[lane]}
        for hero, hits in counts.items()
    }}


@lru_cache(maxsize=4)
def current_lanes(before: date) -> LaneSample:
    # 一个进程只使用同一份校验过的发布库。按上海决策日更新，不缓存读取失败。
    with closing(connect()) as db:
        return {"league": str(before.year), **annual_lanes(db, before.year, before)}
