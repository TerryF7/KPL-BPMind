"""每组在独立 Python 进程中采集。无参数时只读已有轨迹。"""

import argparse
import asyncio
import json
from pathlib import Path

from eval.shared.files import dump
from .run import collect

ROOT = Path(__file__).resolve().parents[3] / "data/verification/agent-benchmark-final"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", choices=["A", "B", "C"])
    parser.add_argument("--directory", type=Path, default=ROOT)
    args = parser.parse_args()
    output = args.directory
    if args.arm:
        output.mkdir(exist_ok=True, parents=True)
        name = output / f"{args.arm}.json"
        if name.exists():
            parser.error("已有该组结果，请换目录")
        data = asyncio.run(collect(args.arm))
        dump(name, data)
        print(name, len(data["rows"]))
    else:
        from .report import report
        report(output, [json.loads((output / f"{a}.json").read_text()) for a in "ABC"])


if __name__ == "__main__":
    main()
