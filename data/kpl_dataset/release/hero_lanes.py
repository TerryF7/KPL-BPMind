"""在 KPL 发布库中查询英雄分路。"""

import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

DATABASE = Path(__file__).resolve().parents[2] / "kpl-data.sqlite3"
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
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(QUERY.read_text(encoding="utf-8"), params)]
