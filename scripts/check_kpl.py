"""自动准备并核验 KPL 数据集 SQLite，或仅校验指定的本地文件。"""

import argparse
import sys
from pathlib import Path

# 前端和 CI 可用系统 Python 直接执行，无需安装后端或模型依赖。
if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from kpl_core.dataset import VERSION, check, resolve_database


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, help="只读校验指定文件，不联网")
    parser.add_argument("--print-path", action="store_true", help="仅输出已校验的文件路径")
    args = parser.parse_args()
    try:
        if args.database is None:
            database = resolve_database()
            version = VERSION
        else:
            database = args.database
            version = check(database)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(database.absolute() if args.print_path else f"KPL v{version} 数据集已校验 {database}")


if __name__ == "__main__":
    main()
