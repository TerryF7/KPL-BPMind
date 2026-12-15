"""跨届复盘只读查询。限定到同一个经过校验的报告快照，按英雄合并全部分路。"""

import sqlite3
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from time import monotonic

from kpl_core.dataset import SHA256, connect

from .tournament import LookupProblem, Report, _event, _snapshots, _validate

_stop = ContextVar("comparison_stop", default=None)


@contextmanager
def query_limit(cancelled, deadline):
    """asyncio.to_thread 复制本次请求上下文，工作线程通过进度回调协作退出。"""
    token = _stop.set(lambda: cancelled.is_set() or monotonic() >= deadline)
    try:
        yield
    finally:
        _stop.reset(token)


@contextmanager
def _open(path=None):
    stop = _stop.get()
    if stop and stop():
        raise TimeoutError
    with closing(connect(path)) as db:
        if stop:
            db.execute("PRAGMA busy_timeout=100")
            db.set_progress_handler(stop, 1000)
        try:
            yield db
        except sqlite3.OperationalError as exc:
            if stop and stop():
                raise TimeoutError from exc
            raise
        if stop and stop():
            raise TimeoutError


@dataclass(frozen=True)
class Snapshot:
    path: Path
    stamp: tuple[int, int, int, int]
    leagues: tuple[str, ...]
    source: str = SHA256


@dataclass(frozen=True)
class Pool:
    snapshot: Snapshot
    events: tuple[tuple[str, str], ...]
    team_id: str
    team: str
    player: str
    games: int
    # 英雄 ID、名称和使用局数，完整汇总后才截取前三名。
    heroes: tuple[tuple[str, str, int], ...]


def _stamp(path):
    info = path.stat()
    return info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size


def _aggregate(db, report, snapshot, events, team, player):
    team_id = report.entity("战队", team)[0] if team else None
    people = report.rows("""
        SELECT p.team, t.name, p.player, p.regular, p.pool_size
        FROM players p JOIN teams t USING(league,team)
        WHERE league=? AND player=? COLLATE NOCASE AND (? IS NULL OR p.team=?)
    """, player, team_id, team_id)
    if len(people) != 1:
        raise LookupProblem("请核对选手全名、战队和赛事，当前无法唯一匹配。")
    person, = people
    heroes = tuple(tuple(row) for row in db.execute("""
        SELECT m.hero, h.name, sum(m.games) AS uses
        FROM mastery m JOIN heroes h USING(league,hero)
        WHERE m.league=? AND m.team=? AND m.player=?
        GROUP BY m.hero,h.name ORDER BY uses DESC, CAST(m.hero AS INTEGER),m.hero
    """, (report.league, person["team"], person["player"])))
    if len(heroes) != person["pool_size"] or sum(row[2] for row in heroes) != person["regular"]:
        raise ValueError("出场汇总与普通局样本不一致")
    return Pool(snapshot, events, person["team"], person["name"], person["player"], person["regular"], heroes)


def prepare_comparison(league):
    """首次准备可能超过单步的读库时限。先核对两届数据，已有网页快照时直接走正常查询。"""
    from analytics import web

    if not web.snapshot_path().is_file():
        _lookup(league)


def player_pool(league, team, player):
    return _lookup(league, team, player)


def _lookup(league, team=None, player=None):
    with _open() as release:
        current = _event(release, league)
        editions = [current]
        try:
            editions.append(_event(release, current[0], relative="previous"))
        except LookupProblem:
            pass  # 首届仍可展示本届结果。
    events = tuple((code, name) for code, name, _ in editions)
    for path, kind in _snapshots():
        if not path.is_file():
            continue
        try:
            snapshot = Snapshot(path, _stamp(path), tuple(code for code, _ in events))
            with _open(path) as db:
                tables = _validate(db, kind)
                for code, name, counts in editions:
                    row, = db.execute("SELECT * FROM events WHERE league=?", (code,))
                    if (row["name"], row["series"], row["games"]) != (name, *counts[:2]):
                        raise ValueError("复盘库与发布库赛事不一致")
                    if code == current[0]:
                        report = Report(db, row, counts[2], "pool", tables)
                if player is None:
                    return
                return _aggregate(db, report, snapshot, events, team, player)
        except (LookupProblem, TimeoutError):
            raise
        except (OSError, sqlite3.Error, ValueError, IndexError):
            continue
    raise OSError("缺少可核对的赛事快照")


@dataclass(frozen=True)
class Rate:
    hits: int
    total: int
    loaded: float


@lru_cache(maxsize=256)
def _rate(snapshot: Snapshot, league_id: str, hero_id: str):
    with _open(snapshot.path) as db:
        row = db.execute("""
            SELECT eligible_first_picks, available_first FROM heroes WHERE league=? AND hero=?
        """, (league_id, hero_id)).fetchone()
    if row is None or None in row:
        raise LookupProblem("缺少该英雄的赛事记录")
    hits, total = row
    if not 0 <= hits <= total:
        raise LookupProblem("一抢计数不一致")
    return Rate(hits, total, monotonic())


def read_rate(snapshot, league_id, hero_id):
    # 授权在缓存命中之前检查。包含快照文件身份、来源版本、允许的两届和查询参数。
    if league_id not in snapshot.leagues or snapshot.source != SHA256:
        raise PermissionError("超出复盘范围")
    if snapshot.stamp != _stamp(snapshot.path):
        raise OSError("复盘快照已更新")
    result = _rate(snapshot, league_id, hero_id)
    if snapshot.stamp != _stamp(snapshot.path):
        raise OSError("查询期间复盘快照已变化")
    return result
