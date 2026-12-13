"""只读校验本地 KPL 比赛库与版本清单。"""

import argparse
import hashlib
import json
import re
from pathlib import Path

RELEASE = Path(__file__).resolve().parents[1] / "data/kpl-release"
DATABASE = RELEASE / "kpl-data.sqlite3"


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def check(database=DATABASE):
    release = json.loads((RELEASE / "kpl-release.json").read_text(encoding="utf-8"))
    try:
        version = release["version"]
        expected = release["sha256"][DATABASE.name]
        valid = re.fullmatch(r"\d+\.\d+\.\d+", version) and re.fullmatch(r"[0-9a-f]{64}", expected)
    except (KeyError, TypeError):
        valid = False
    if not valid:
        raise ValueError("无效的 KPL 版本清单")
    if database.is_symlink() or not database.is_file():
        raise ValueError(f"请将 KPL v{version} 的 SQLite 普通文件放在 {database}")
    if digest(database) != expected:
        raise ValueError(f"{database} 的 SHA-256 与 KPL v{version} 版本清单不符")
    return version


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        print(f"KPL v{check()} 已校验 {DATABASE.name}")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
