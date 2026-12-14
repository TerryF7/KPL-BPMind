"""本地复盘库的版本、位置与来源校验。查询期间不导入模型或触发构建。"""

import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from kpl_core.dataset import SHA256, VERSION, connect

from . import ANALYTICS_VERSION

REPORTS = Path(__file__).resolve().parents[1] / "data/analytics"
# 模型特征、拟合、重抽方法或离线报告结构变化时递增。基础统计和网页格式各自独立。
MODEL_VERSION = 1
ALL_EVENTS = "2020-onward"


def _prefix():
    return f"full-v{VERSION}-{SHA256[:12]}-a{ANALYTICS_VERSION}-m{MODEL_VERSION}-d"


def full_directory(league=None, draws=500):
    if league is not None and not re.fullmatch("[0-9]{1,12}", league):
        raise ValueError("请提供数字赛事 ID")
    if type(draws) is not int or draws < 0:
        raise ValueError("重抽次数必须是非负整数")
    return REPORTS / f"{_prefix()}{draws}-{league or ALL_EVENTS}"


def source_row(db):
    rows = db.execute("SELECT * FROM source LIMIT 2").fetchall()
    source = dict(rows[0]) if len(rows) == 1 else {}
    if (source.get("version"), source.get("sha256")) != (VERSION, SHA256):
        raise ValueError(f"复盘库与 KPL-Dataset v{VERSION} 版本或来源摘要不符")
    return source


def check_report(db, *, legacy=False):
    source = source_row(db)
    draws = source.get("draws")
    if type(draws) is not int or draws < 0 or "web_schema_version" in source:
        raise ValueError("缺少复盘模型重抽参数")
    if legacy and set(source) in ({"version", "sha256", "draws"}, {"version", "sha256", "draws", "analytics_version"}):
        # 旧目录确实存有第一版全量报告。新报告损坏时不得按旧版绕过模型校验。
        if (ANALYTICS_VERSION, MODEL_VERSION, source.get("analytics_version", 1)) != (1, 1, 1):
            raise ValueError("旧版复盘统计或模型版本不符")
        return source
    if (source.get("analytics_version"), source.get("model_version")) != (ANALYTICS_VERSION, MODEL_VERSION):
        raise ValueError("复盘统计口径或模型版本不符")
    created = source.get("generated_at")
    if not isinstance(created, str) or datetime.fromisoformat(created).tzinfo is None:
        raise ValueError("缺少带时区的报告生成时间")
    return source


def full_candidates():
    """只发现全量默认目录。新报告按生成时间排序，同一时刻优先重抽次数多的版本。"""
    candidates = []
    for path in REPORTS.glob(f"{_prefix()}*-{ALL_EVENTS}/events.sqlite3"):
        if not path.is_file():
            continue
        try:
            with closing(connect(path)) as db:
                source = check_report(db)
            if source.get("scope") != ALL_EVENTS or full_directory(draws=source["draws"]) != path.parent:
                continue
            timestamp = datetime.fromisoformat(source["generated_at"]).timestamp()
            candidates.append((timestamp, source["draws"], path))
        except (OSError, sqlite3.Error, ValueError, OverflowError):
            continue
    for _, _, path in sorted(candidates, reverse=True):
        yield path, "full"
    yield REPORTS / f"v{VERSION}-{ALL_EVENTS}/events.sqlite3", "legacy"
