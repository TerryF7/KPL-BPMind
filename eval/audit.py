"""审计修订发布库、队伍与时间范围。只读核对已解析的发布库。"""

import argparse
import json
from pathlib import Path

from .datasets.audit import audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path)
    parser.add_argument("--include-replication", action="store_true", help="同时核对不重叠的双日复查窗口")
    args = parser.parse_args()
    report = audit(args.database, include_replication=args.include_replication)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
