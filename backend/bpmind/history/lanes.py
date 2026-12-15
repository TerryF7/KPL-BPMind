"""在 KPL 发布库中查询英雄分路。"""

import asyncio
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

from kpl_core.dataset import connect
from kpl_core.lanes import current_lanes

from ..schemas import Context, FinishedPosition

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
    # 有赛事限制时用 SQLite 的 CROSS JOIN 固定从赛事到出场的索引查找顺序。
    # 跨赛事查询仍允许优化器先按英雄筛选出场。所有用户输入都只通过参数绑定。
    scoped = league_id is not None or params["league_name"] is not None
    sql = QUERY.read_text(encoding="utf-8").format(join="CROSS JOIN" if scoped else "JOIN")
    with closing(connect(database)) as db:
        return [dict(row) for row in db.execute(sql, params)]


async def with_match_lanes(position: Context | FinishedPosition) -> Context | FinishedPosition:
    """模拟器只传决策日。保留离线合成局面和受限回放中已冻结的分路。"""
    if not isinstance(position, Context) or not (ref := position.bp_reference):
        return position
    if ref.league_id or ref.start or ref.before:
        return position
    try:
        sample = await asyncio.to_thread(current_lanes, ref.cutoff)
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
