"""按届复盘的本地缓存。报告范围和重抽次数由服务端决定。"""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass

from kpl_core.dataset import connect

# 限制同时拟合的任务数，不占用问答、读库共用的线程池。
WORKER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="event-report")
WAIT_SECONDS = 600


@dataclass(frozen=True)
class Request:
    league: str
    name: str
    series: int
    games: int
    draws: int

    def __post_init__(self):
        if self.draws not in (0, 500):
            raise ValueError("仅支持点估计或 500 次重抽")

    @property
    def output(self):
        from analytics import catalog

        return catalog.REPORTS / "on-demand" / catalog.full_directory(self.league, self.draws).name

    def matches(self, row):
        return (row["name"], row["series"], row["games"]) == (self.name, self.series, self.games)

    def find(self):
        from analytics import catalog

        for path, _ in catalog.full_candidates():
            if self._valid(path, catalog.ALL_EVENTS):
                return path
        return self.single()

    def single(self):
        from analytics import catalog

        for draws in (500, 0):
            if draws < self.draws:
                continue
            folder = catalog.full_directory(self.league, draws)
            for location in (folder, catalog.REPORTS / "on-demand" / folder.name):
                path = location / "events.sqlite3"
                if self._valid(path, self.league, draws):
                    return path
        return None

    def _valid(self, path, scope, draws=None):
        from analytics import catalog

        if not path.is_file():
            return False
        try:
            with closing(connect(path)) as db:
                source = catalog.check_report(db)
                if source["scope"] != scope or source["draws"] < self.draws:
                    return False
                if draws is not None and source["draws"] != draws:
                    return False
                check_tables(db, full=True)
                row, = db.execute("SELECT * FROM events WHERE league=?", (self.league,))
                return self.matches(row)
        except (OSError, sqlite3.Error, IndexError, KeyError, TypeError, ValueError):
            return False

    def prepare(self):
        from analytics.report import build

        folder = self.output
        folder.parent.mkdir(parents=True, exist_ok=True)
        # 同届共用进程间锁，先完成的区间报告可直接供点估计使用。
        with closing(sqlite3.connect(folder.parent / f".{self.league}.lock", timeout=WAIT_SECONDS)) as lock:
            lock.execute("BEGIN IMMEDIATE")
            if path := self.find():
                return path
            build(folder, self.league, self.draws)
            path = folder / "events.sqlite3"
            if not self._valid(path, self.league, self.draws):
                raise ValueError("新生成的单届报告未通过核验")
            return path


class BuildNeeded(Exception):
    def __init__(self, request: Request):
        super().__init__("本届报告尚未生成")
        self.request = request


def check_tables(db, *, full):
    required = {"events", "teams", "heroes", "players", "mastery", "allies", "opponents"}
    if full:
        required.update({"conditions", "turns", "stages", "lanes"})
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not required <= tables:
        raise ValueError("赛事分析缺少数据表")
    return required
