"""从项目根目录运行 python -m analytics。"""

import argparse
from pathlib import Path

from kpl_core.dataset import VERSION

from .report import build


def main():
    parser = argparse.ArgumentParser(description="按完整赛事生成 2020 赛季起的复盘库")
    parser.add_argument("--league", help="单届赛事 ID，默认分析全量")
    parser.add_argument("--output", type=Path, help="新的本地目录")
    parser.add_argument("--draws", type=int, default=500, help="系列赛重抽次数，0 表示只算点估计")
    args = parser.parse_args()
    output = args.output or Path("data/analytics") / f"v{VERSION}-{args.league or '2020-onward'}"
    build(output, args.league, args.draws)
    print(output)


if __name__ == "__main__":
    main()
