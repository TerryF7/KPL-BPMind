"""查询 KPL 历史分路与 BP 关系。"""

import argparse
import json
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from kpl_core.competitions import MAX_DAYS, REFERENCE_LEAGUES
from kpl_core.dataset import check

from .lanes import query_hero_lanes
from .relations import query_hero_relations


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    lanes = commands.add_parser("hero-lanes", help="统计发布库里某位英雄的分路出场")
    hero = lanes.add_mutually_exclusive_group(required=True)
    hero.add_argument("--hero-id", help="英雄 ID")
    hero.add_argument("--hero-name", help="英雄全名")
    lanes.add_argument("--league-id", help="腾讯赛事 ID")
    lanes.add_argument("--start", type=date.fromisoformat, help="起始开赛日期（含），YYYY-MM-DD")
    lanes.add_argument("--end", type=date.fromisoformat, help="截止开赛日期（含），YYYY-MM-DD")
    lanes.add_argument("--db", type=Path, help="直接读取指定发布库，不自动下载")

    relations = commands.add_parser("bp-relations", help="查询一位英雄在近期 2026 KPL 常规 BP 中的关系")
    relations.add_argument("--hero", required=True, help="英雄全名或 ID")
    relations.add_argument("--before", type=date.fromisoformat, required=True,
                           help="截止日期（不含），YYYY-MM-DD，最晚为上海当日")
    relations.add_argument("--start", type=date.fromisoformat,
                           help=f"起始日期（含），YYYY-MM-DD，默认取截止日期前 {MAX_DAYS} 天")
    relations.add_argument("--league-id", choices=REFERENCE_LEAGUES,
                           help="腾讯赛事 ID，默认取范围内最近一届适用赛事")
    relations.add_argument("--turn", type=int, help="BP 手次（1–20）")
    relations.add_argument("--db", type=Path, help="直接读取指定发布库，不自动下载")

    args = parser.parse_args(argv)
    try:
        if args.db is not None:
            check(args.db)
        if args.command == "hero-lanes":
            if args.start and args.end and args.start > args.end:
                lanes.error("--start 不能晚于 --end")
            result = query_hero_lanes(
                hero_id=args.hero_id, hero_name=args.hero_name, league_id=args.league_id,
                start=args.start, end=args.end, database=args.db,
            )
        else:
            if args.before > datetime.now(ZoneInfo("Asia/Shanghai")).date():
                relations.error("--before 不能晚于上海当日")
            result = query_hero_relations(
                args.hero.strip(), start=args.start or args.before - timedelta(days=MAX_DAYS),
                before=args.before, league_id=args.league_id, turn=args.turn, database=args.db,
            )
    except (OSError, sqlite3.Error, ValueError, OverflowError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
