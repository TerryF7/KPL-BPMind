"""默认复算已保存的轨迹。使用 --collect 在新目录采集并评分。"""

import argparse
import asyncio
import json
from pathlib import Path

from eval.shared.files import dump
from .report import report
from .run import collect

ROOT = Path(__file__).resolve().parents[3] / "data/verification/agent-benchmark-current"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collect", action="store_true")
    parser.add_argument("--directory", type=Path, default=ROOT)
    args = parser.parse_args()
    output = args.directory
    path = output / "answers.json"
    if args.collect:
        if path.exists() or (output / "report.md").exists():
            parser.error("已有结果，请换目录")
        output.mkdir(exist_ok=True, parents=True)
        data = asyncio.run(collect())
        dump(path, data)
    elif path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        parser.error("找不到答卷，请先用 --collect 采集")
    report(output, data)


if __name__ == "__main__":
    main()
