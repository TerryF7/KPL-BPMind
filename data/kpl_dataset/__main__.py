"""KPL 数据集命令行入口。"""

import argparse
import fcntl
import sys
from contextlib import closing
from pathlib import Path

from .archive import Archive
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
