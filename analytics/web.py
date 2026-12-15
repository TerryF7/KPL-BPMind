"""按届导出网页所需的统计字段。开发服务器和 Pages 构建共用同一份投影。"""

import json
import re
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from tempfile import TemporaryDirectory

from . import ANALYTICS_VERSION

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "backend"))

from kpl_core.dataset import SHA256, VERSION, connect

from kpl_core.lanes import annual_lanes, match_lanes

from .catalog import REPORTS, source_row


# 网页数据字段或格式有变化时递增，不改变离线报告。
WEB_SCHEMA_VERSION = 2


def snapshot_path():
    return REPORTS / f"web-v{VERSION}-{SHA256[:12]}-a{ANALYTICS_VERSION}-s{WEB_SCHEMA_VERSION}" / "events.sqlite3"


def build_snapshot():
    """仅生成网页需要的表，完成校验后原子发布。保留旧版本和独立复盘报告。"""
    from .events import events
    from .report import append_rows, tables

    path = snapshot_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / path.name
        with closing(connect()) as release, closing(sqlite3.connect(staged)) as db:
            db.row_factory = sqlite3.Row
            db.execute("""CREATE TABLE source(version TEXT, sha256 TEXT,
                       analytics_version INTEGER, web_schema_version INTEGER) STRICT""")
            db.execute("INSERT INTO source VALUES (?,?,?,?)",
                       (VERSION, SHA256, ANALYTICS_VERSION, WEB_SCHEMA_VERSION))
            for event in events(release):
                for name, rows in tables(event):
                    append_rows(db, event.id, name, rows)
            event_index(db, release)
            db.commit()
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("网页统计库未通过一致性检查")
        staged.replace(path)
    return path


def web_snapshot(*, in_process=False):
    """网页和问答共用同一份快照。仅缺失时加跨进程锁，进程退出自动释放。"""
    path = snapshot_path()
    if path.is_file():
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    # 锁与只读发布库、快照分离。等待方拿到锁后复查原子发布的结果。
    with closing(sqlite3.connect(path.parent / ".build.lock", timeout=40)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        if path.is_file():
            return path
        if in_process:
            return build_snapshot()
        subprocess.run(
            ["uv", "run", "--locked", "--group", "analytics", "python", "-m", "analytics.web", "build"],
            cwd=ROOT, stdout=sys.stderr, check=True,
        )
    return path


def detail(db, league):
    def rows(sql):
        return [dict(row) for row in db.execute(sql, (league,))]

    return dict(
        heroes=rows("""SELECT hero, name, picks, bans, wins, blue_picks, first_picks, eligible_first_picks,
                              available_first, blind_picks, blind_wins
                       FROM heroes WHERE league=? ORDER BY picks+bans DESC, picks DESC, hero"""),
        teams=rows("""SELECT team, name, games, wins, series, series_wins, rosters, changes_in_series
                      FROM teams WHERE league=? ORDER BY win_rate DESC, games DESC, team"""),
        players=rows("""SELECT team, player, main_lane, games, wins, regular, pool_size, effective_pool
                        FROM players WHERE league=? ORDER BY games DESC, wins DESC, team, player"""),
        mastery=rows("""SELECT team, player, hero, lane, games, wins FROM mastery
                        WHERE league=? ORDER BY games DESC, wins DESC, hero"""),
        # 每对只发一次。对方胜局由这对英雄的交手局数减去本方胜局得到。
        allies=list(map(tuple, db.execute(
            "SELECT hero, partner, games, wins FROM allies WHERE league=?", (league,)))),
        opponents=list(map(tuple, db.execute(
            "SELECT hero, opponent, games, wins FROM opponents WHERE league=? AND hero<opponent", (league,)))),
    )


def event_index(db, release):
    scores = {league: (series, games, blue) for league, series, games, blue in release.execute("""
        SELECT league_id, count(DISTINCT match_key), count(*), sum(win_camp=1)
          FROM games JOIN matches USING(match_key)
         WHERE win_camp IN (1,2) GROUP BY league_id
    """)}
    events = []
    for row in db.execute("""
        SELECT league, name, start, end, series, games, regular, blind, entrants, pool_known,
               kpl_teams, kpl_players, hero_count, invalid_time_series
          FROM events ORDER BY start DESC, league
    """):
        code = row["league"]
        score = scores.pop(code, None)
        if not re.fullmatch(r"[0-9]+", code) or not score or score[:2] != (row["series"], row["games"]):
            raise ValueError(f"赛事 {code} 的场局数与发布库不符")
        events.append(dict(row, blue=score[2]))
    if scores or not events:
        raise ValueError("赛事报告不完整，请使用全量复盘库")
    return events


def check_source(db):
    source = source_row(db)
    versions = source.get("analytics_version"), source.get("web_schema_version")
    if "draws" in source or versions != (ANALYTICS_VERSION, WEB_SCHEMA_VERSION):
        raise ValueError("网页统计口径或格式版本不符，请重新生成网页快照")


def read(key, path=None):
    if key == "lanes":
        before = datetime.now(ZoneInfo("Asia/Shanghai")).date()
        with closing(connect()) as db:
            return {**match_lanes(db, before), "annual": annual_lanes(db, before.year, before)}
    with closing(connect(path if path is not None else web_snapshot())) as db:
        check_source(db)
        if key not in ("index", "all"):
            present = db.execute("SELECT 1 FROM events WHERE league=?", (key,)).fetchone()
            return detail(db, key) if present else None
        with closing(connect()) as release:
            events = event_index(db, release)
        if key == "index":
            return events
        return {"index": events, "lanes": read("lanes"), **{e["league"]: detail(db, e["league"]) for e in events}}


if __name__ == "__main__":
    key, = sys.argv[1:]
    if key == "build":
        print(build_snapshot())
    else:
        print(json.dumps(read(key), ensure_ascii=False, separators=(",", ":"), allow_nan=False))
