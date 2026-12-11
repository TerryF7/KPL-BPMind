"""供 BP 问答查询腾讯赛事发布库的英雄分路统计。"""

import json
import re
import sqlite3
from datetime import date
from typing import Self

from langchain.tools import tool
from pydantic import BaseModel, ConfigDict, model_validator

from data.kpl_dataset.release.hero_lanes import query_hero_lanes


class HeroLaneLookup(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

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


@tool(args_schema=HeroLaneLookup)
def get_hero_lane_stats(hero: str, league: str | None, start: str | None, end: str | None) -> str:
    """查询一位英雄在已收录职业比赛的分路出场次数和比例。

    hero 填英雄全名或 ID。league 填带年份的腾讯赛事名称或赛事 ID。
    start 和 end 填 YYYY-MM-DD，按系列赛开赛日筛选，包含首尾。
    省略的筛选填 null。用户只指定赛年时，用对应年份的起止日期。
    """
    hero = hero.strip()
    league = league.strip() if league else None
    hero_is_id = hero.isascii() and hero.isdecimal()
    league_is_id = bool(league and league.isascii() and league.isdecimal())
    result = {"hero": hero, "league": league, "start": start, "end": end}
    try:
        result["rows"] = query_hero_lanes(
            hero_id=hero if hero_is_id else None, hero_name=None if hero_is_id else hero,
            league_id=league if league_is_id else None, league_name=None if league_is_id else league,
            start=date.fromisoformat(start) if start else None, end=date.fromisoformat(end) if end else None,
        )
    except (OSError, sqlite3.Error):
        result["error"] = "本地 KPL 赛事库暂时无法读取。"
    return json.dumps(result, ensure_ascii=False)
