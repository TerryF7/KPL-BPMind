"""供 BP 问答查询腾讯赛事发布库的英雄分路统计。"""

import re
import sqlite3
from datetime import date
from typing import Self

from pydantic import model_validator

from ..dataset import DATABASE
from ..history.lanes import query_hero_lanes
from ..schemas import StrictModel


class HeroLaneLookup(StrictModel):
    hero: str
    league: str | None
    start: str | None
    end: str | None

    @model_validator(mode="after")
    def check_scope(self) -> Self:
        if not 1 <= len(self.hero.strip()) <= 80:
            raise ValueError("请指定一位英雄的全名或 ID。")
        if self.league is not None and not 1 <= len(self.league.strip()) <= 100:
            raise ValueError("赛事须填写名称或 ID，或使用 null。")
        for value in (self.start, self.end):
            if value is not None and (not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)
                                      or date.fromisoformat(value).isoformat() != value):
                raise ValueError("日期须填写 YYYY-MM-DD，或使用 null。")
        if self.start and self.end and self.start > self.end:
            raise ValueError("起始日期不能晚于截止日期。")
        return self


def lane_stats(args: HeroLaneLookup) -> dict:
    hero = args.hero.strip()
    league = args.league.strip() if args.league else None
    hero_is_id = hero.isascii() and hero.isdecimal()
    league_is_id = bool(league and league.isascii() and league.isdecimal())
    result = {"hero": hero, "league": league, "start": args.start, "end": args.end}
    try:
        result["rows"] = query_hero_lanes(
            database=DATABASE,
            hero_id=hero if hero_is_id else None, hero_name=None if hero_is_id else hero,
            league_id=league if league_is_id else None, league_name=None if league_is_id else league,
            start=date.fromisoformat(args.start) if args.start else None,
            end=date.fromisoformat(args.end) if args.end else None,
        )
    except (OSError, sqlite3.Error):
        result["error"] = "本地 KPL 赛事库暂时无法读取。"
    return result
