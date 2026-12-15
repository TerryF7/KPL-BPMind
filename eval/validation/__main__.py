import argparse
from pathlib import Path

from kpl_core.dataset import VERSION

from .report import PROTOCOLS, run


def main():
    parser = argparse.ArgumentParser(description="时间外验证英雄、战队和选手信号")
    parser.add_argument("--protocol", choices=PROTOCOLS)
    parser.add_argument("--draws", type=int, default=2000)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    group = args.protocol or "all"
    output = args.output or Path("data/verification") / f"analytics-v{VERSION}-{group}-2019"
    run(output, args.draws, args.protocol)
    print(output)


if __name__ == "__main__":
    main()
