"""只读 KPL 比赛库和指定的本地答卷，输出 Markdown，不连接模型。"""

import argparse
from contextlib import closing
from pathlib import Path

from kpl_core.dataset import connect

from . import TASKS, TITLES


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, allow_abbrev=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""其他评估入口
  python -m eval.audit --include-replication   核对短窗与发布库
  python -m eval.collect pick --split finals  预览出题数量
  python -m eval.recommendations.choice       对照不同推荐证据
  python -m eval.validation                   复算赛事基线
  python -m eval.winrate.verify               只读核验已有胜率批次
  python -m eval.winrate --help               查看胜率与逐手回放参数""",
    )
    parser.add_argument("--split", choices=TITLES, default="development", help="默认春夏开发集")
    parser.add_argument("--answers-dir", type=Path, help="只读答卷目录，默认 data/assessment")
    for name, title in TASKS.items():
        parser.add_argument("--" + name.replace("_", "-"), metavar="RUN", help=title + "批次名")
    args = parser.parse_args()
    runs = {key: getattr(args, key) for key in TASKS if getattr(args, key) is not None}
    if args.answers_dir is not None and not runs:
        parser.error("--answers-dir 需要同时指定至少一个批次名")
    from .bp import report

    try:
        with closing(connect()) as db:
            print(report.render(db, args.split, runs, directory=args.answers_dir))
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
