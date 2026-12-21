"""在 KPL 发布库中查询英雄分路。"""

import asyncio
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

from kpl_core.dataset import connect
from kpl_core.lanes import current_lanes

from ..schemas import Context, FinishedPosition
from .advice import season_for

QUERY = Path(__file__).with_name("hero_lane_stats.sql")


def query_hero_lanes(
    *, hero_id: str | None = None, hero_name: str | None = None,
    league_id: str | None = None, league_name: str | None = None,
    start: date | None = None, end: date | None = None, database: Path | None = None,
) -> list[dict]:
    params = {
        "hero_id": hero_id,
        "hero_name": hero_name,
        "league_id": league_id,
        "league_name": league_name.replace(" ", "").replace("年", "") if league_name else None,
        "start": start.isoformat() if start else None,
        "end": end.isoformat() if end else None,
    }
    # 单届或一年内的查询先筛系列赛，避免扫描全库出场记录。跨度更大时允许先按英雄过滤。
    short_range = start is not None and end is not None and (end - start).days <= 365
    scoped = league_id is not None or params["league_name"] is not None or short_range
    sql = QUERY.read_text(encoding="utf-8").format(join="CROSS JOIN" if scoped else "JOIN")
    with closing(connect(database)) as db:
        return [dict(row) for row in db.execute(sql, params)]


def _draft_sample(position: Context):
    ref = position.bp_reference
    sample = current_lanes(ref.cutoff)
    if sample["games"] or sample["league"] != str(ref.cutoff.year):
        return sample
    # 元旦至首场完赛前，只有近期样本充分、且确为主要分路的英雄可用于补位。
    data = season_for(ref)
    if not data or not data.games:
        return sample
    counts = {}
    names = {h.id: h.name for h in position.legal_heroes}
    names.update((a.hero_id, a.hero) for a in position.history)
    for hero, lanes in data.lane_games.items():
        if hero in names and data.names.get(hero) != names[hero]:
            continue
        for lane, games in lanes.items():
            evidence = data.evidence("lane", hero, lane)
            if games * 2 > data.pick_games[hero] and evidence and evidence.reliable:
                counts[hero] = {lane: games}
    return dict(league="rolling", name=f"{data.start or ref.since} 起的历史记录（当年暂无样本，仅推断主分路）", games=data.games, counts=counts)


async def with_match_lanes(position: Context | FinishedPosition) -> Context | FinishedPosition:
    """模拟器只传决策日。保留离线合成局面和受限回放中已冻结的分路。"""
    if not isinstance(position, Context) or not (ref := position.bp_reference):
        return position
    if not ref.uses_season:
        return position
    try:
        sample = await asyncio.to_thread(_draft_sample, position)
    except (OSError, sqlite3.Error):
        sample = {"league": "", "name": "", "games": 0, "counts": {}}

    counts = sample["counts"]
    result = position.model_copy(update={
        "history": [a.model_copy(update={"lanes": list(counts.get(a.hero_id, ())) if a.kind == "pick" else None})
                    for a in position.history],
        "legal_heroes": [h.model_copy(update={"lanes": list(counts.get(h.id, ()))}) for h in position.legal_heroes],
    })
    result._lane_sample = sample
    return result
