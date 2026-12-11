"""KPL 数据集命令行入口。"""

import argparse
import fcntl
import json
import sys
from contextlib import closing
from datetime import date
from pathlib import Path

from .archive import Archive
from .release.hero_lanes import DATABASE, query_hero_lanes
from .release.update import update_release
from .snapshot.build import publish
from .sources import matches, news

DATA_DIR = Path(__file__).resolve().parents[1]
ARCHIVE_PATH = Path("raw/kpl/responses.sqlite3")


def main(argv=None):
    parser = argparse.ArgumentParser(description="腾讯公开接口 KPL 数据集")
    # 归档路径既可作为全局选项，也可跟在对应的子命令后。
    parser.add_argument("--archive", type=Path, help="腾讯原始响应归档")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--archive", type=Path, default=argparse.SUPPRESS, help="腾讯原始响应归档")
    commands = parser.add_subparsers(dest="command", required=True)

    update = commands.add_parser("update", parents=[common], help="增量更新已发布的比赛 SQLite、JSONL 和介绍")
    update.add_argument("--data-dir", type=Path, default=DATA_DIR, help="包含三个 kpl-data 文件的发布目录")
    update.add_argument("--since-year", type=int, default=2026, help="扫描的起始赛事年份，默认 2026")
    update.add_argument("--offline", action="store_true", help="仅使用归档中已有的腾讯响应")

    lanes = commands.add_parser("hero-lanes", help="统计发布库里某位英雄的分路出场")
    hero = lanes.add_mutually_exclusive_group(required=True)
    hero.add_argument("--hero-id", help="英雄 ID")
    hero.add_argument("--hero-name", help="英雄全名")
    lanes.add_argument("--league-id", help="腾讯赛事 ID")
    lanes.add_argument("--start", type=date.fromisoformat, help="起始开赛日期（含），YYYY-MM-DD")
    lanes.add_argument("--end", type=date.fromisoformat, help="截止开赛日期（含），YYYY-MM-DD")
    lanes.add_argument("--db", type=Path, default=DATABASE, help="发布库路径")

    collect = commands.add_parser("collect", parents=[common], help="收集原始接口响应到本地归档")
    collect.add_argument("--only", choices=("matches", "news"))
    collect.add_argument("--refresh", action="store_true", help="重新检查接口数据")

    build = commands.add_parser("build", parents=[common], help="离线构建完整分析快照（SQLite、CSV 与覆盖报告）")
    build.add_argument("--output", type=Path, default=DATA_DIR / "kpl")
    build.add_argument("--revision", type=int, help="按指定归档序号复现快照")

    raw = commands.add_parser("raw", parents=[common], help="离线读取一个腾讯接口的原始响应")
    raw.add_argument("url")
    raw.add_argument("--revision", type=int)
    args = parser.parse_args(argv)

    if args.command == "hero-lanes":
        if args.start and args.end and args.start > args.end:
            lanes.error("--start 不能晚于 --end")
        rows = query_hero_lanes(
            hero_id=args.hero_id, hero_name=args.hero_name, league_id=args.league_id,
            start=args.start, end=args.end, database=args.db,
        )
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return

    if args.command == "update":
        path = args.archive or args.data_dir / ARCHIVE_PATH
        with closing(Archive(path, offline=args.offline)) as archive:
            result = update_release(args.data_dir, archive, since_year=args.since_year)
        print(f"新增小局 {result.added_games}，移出英雄改动 {result.removed_hero_changes}，"
              f"更新文件 {', '.join(result.changed_files) or '无'}。")
        return

    path = args.archive or DATA_DIR / ARCHIVE_PATH
    if args.command == "raw":
        with closing(Archive(path, offline=True, revision=args.revision)) as archive:
            sys.stdout.buffer.write(archive.read(args.url))
    elif args.command == "build":
        with closing(Archive(path, offline=True, revision=args.revision)) as archive:
            print(publish(archive, args.output), flush=True)
    else:
        collectors = {"matches": matches.collect, "news": news.collect}
        with closing(Archive(path)) as archive:
            for name in (args.only,) if args.only else collectors:
                lock_path = path.with_name(f"{path.name}.{name}.lock")
                with lock_path.open("a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    collectors[name](archive, args.refresh)


if __name__ == "__main__":
    main()
