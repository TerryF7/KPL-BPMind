"""在 KPL 发布库中查询英雄分路。"""

from contextlib import closing
from datetime import date
from pathlib import Path

from ..dataset import DATABASE, connect

QUERY = Path(__file__).with_name("hero_lane_stats.sql")


def query_hero_lanes(
    *, hero_id: str | None = None, hero_name: str | None = None,
    league_id: str | None = None, league_name: str | None = None,
    start: date | None = None, end: date | None = None, database: Path = DATABASE,
) -> list[dict]:
    params = {
        "hero_id": hero_id,
        "hero_name": hero_name,
        "league_id": league_id,
        "league_name": league_name.replace(" ", "").replace("年", "") if league_name else None,
        "start": start.isoformat() if start else None,
        "end": end.isoformat() if end else None,
    }
    with closing(connect(database)) as db:
        return [dict(row) for row in db.execute(QUERY.read_text(encoding="utf-8"), params)]
