"""供 BP 问答查询腾讯赛事发布库的英雄分路统计。"""

import re
from datetime import date
from typing import Self

from pydantic import field_validator, model_validator

from ..history.lanes import query_hero_lanes
from ..schemas import StrictModel


class HeroLaneLookup(StrictModel):
    hero: str
    league: str | None
    start: str | None
    end: str | None

    @field_validator("hero")
    @classmethod
    def check_hero(cls, value: str) -> str:
        if not 1 <= len(value.strip()) <= 80:
            raise ValueError("请指定一位英雄的全名或 ID。")
        return value

    @field_validator("league")
    @classmethod
    def check_league(cls, value: str | None) -> str | None:
        if value is not None and not 1 <= len(value.strip()) <= 100:
            raise ValueError("赛事须填写名称或 ID，或使用 null。")
        return value

    @field_validator("start", "end")
    @classmethod
    def check_date(cls, value: str | None) -> str | None:
        if value is not None and (not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)
                                  or date.fromisoformat(value).isoformat() != value):
            raise ValueError("日期须填写 YYYY-MM-DD，或使用 null。")
        return value

    @model_validator(mode="after")
    def check_scope(self) -> Self:
        if self.start and self.end and self.start > self.end:
            raise ValueError("起始日期不能晚于截止日期。")
        return self


def lane_stats(args: HeroLaneLookup) -> dict:
    hero = args.hero.strip()
    league = args.league.strip() if args.league else None
    hero_is_id = hero.isascii() and hero.isdecimal()
    league_is_id = bool(league and league.isascii() and league.isdecimal())
    result = {"hero": hero, "league": league, "start": args.start, "end": args.end}
    result["rows"] = query_hero_lanes(
        hero_id=hero if hero_is_id else None, hero_name=None if hero_is_id else hero,
        league_id=league if league_is_id else None, league_name=None if league_is_id else league,
        start=date.fromisoformat(args.start) if args.start else None,
        end=date.fromisoformat(args.end) if args.end else None,
    )
    return result
