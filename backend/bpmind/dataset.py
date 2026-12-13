"""工作台和离线评估共用项目内固定版本的 KPL 发布库。"""

import sqlite3
from pathlib import Path

DATABASE = Path(__file__).resolve().parents[2] / "data" / "kpl-release" / "kpl-data.sqlite3"


def connect(path: Path = DATABASE):
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn
