"""用腾讯公开赛事接口增量更新已发布的 KPL 比赛库和 RAG 语料。"""

import fcntl
import filecmp
import os
import shutil
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from .source import collect_new_games
from .export import write_release_exports


DATABASE = "kpl-data.sqlite3"
CORPUS = "kpl-data.jsonl"
GUIDE = "kpl-data.md"
FILES = (DATABASE, CORPUS, GUIDE)


@dataclass(frozen=True)
class UpdateResult:
    added_games: int
    changed_files: tuple[str, ...]
    removed_hero_changes: int


def _insert(db, table, rows):
    if not rows:
        return
    keys = tuple(rows[0])
    columns = ", ".join(keys)
    values = ", ".join(f":{key}" for key in keys)
    db.executemany(f"INSERT INTO {table} ({columns}) VALUES ({values})", rows)


def _restore(data_dir, journal):
    # 发布只涉及固定的三个文件。即使进程在替换中间退出，也可逐个恢复旧版本。
    for name in FILES:
        backup = journal / name
        if backup.exists():
            os.replace(backup, data_dir / name)
    shutil.rmtree(journal)


def _publish(data_dir, stage, changed, journal):
    # 在覆盖任何文件前准备好完整的一组旧版本。锁覆盖采集、渲染和发布。
    backups = stage / "previous"
    backups.mkdir()
    for name in changed:
        os.link(data_dir / name, backups / name)
    os.replace(backups, journal)
    try:
        for name in changed:
            os.replace(stage / name, data_dir / name)
        # 移出恢复路径表示整批发布成功。随暂存目录一起清理备份。
        os.replace(journal, backups)
    except BaseException:
        _restore(data_dir, journal)
        raise


def update_release(data_dir: Path, archive, *, since_year=2026) -> UpdateResult:
    """更新已有发布包；archive 可用联网归档、只读归档或测试响应实现。"""
    data_dir = Path(data_dir).resolve()
    journal = data_dir / ".kpl-update-previous"
    with (data_dir / ".kpl-update.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if journal.exists():
            _restore(data_dir, journal)
        for name in FILES:
            if not (data_dir / name).is_file():
                raise FileNotFoundError(f"缺少增量更新所需的发布文件：{data_dir / name}")
        with TemporaryDirectory(prefix=".kpl-update-", dir=data_dir) as tmp:
            stage = Path(tmp)
            with closing(sqlite3.connect((data_dir / DATABASE).as_uri() + "?mode=ro", uri=True)) as source, \
                    closing(sqlite3.connect(stage / DATABASE)) as db:
                source.backup(db)
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA foreign_keys=ON")
                legacy = db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='hero_changes'").fetchone()
                schema_before = db.execute("PRAGMA schema_version").fetchone()[0]
                removed = 0
                added = set()
                def fetch(url):
                    return archive.fetch(url, refresh=True)

                with db:
                    if legacy:
                        removed = db.execute("SELECT count(*) FROM hero_changes").fetchone()[0]
                        db.execute("DROP TABLE hero_changes")
                    # 早期发布包没有修订表，继续按原始异常标记处理。
                    if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='data_corrections'").fetchone():
                        db.execute(Path(__file__).with_name("schedule_issues.sql").read_text(encoding="utf-8"))
                    for record in collect_new_games(db, fetch, since_year=since_year):
                        _insert(db, "games", [record.game])
                        _insert(db, "lineups", record.lineups)
                        _insert(db, "bp_actions", record.actions)
                        added.add(record.game["game_id"])
                if legacy:
                    db.execute("VACUUM")
                if db.execute("PRAGMA quick_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("增量 SQLite 的完整性检查未通过")
                write_release_exports(db, data_dir / CORPUS, stage / CORPUS, stage / GUIDE, added)
                schema_changed = db.execute("PRAGMA schema_version").fetchone()[0] != schema_before
            # SQLite 在线备份的页头可能变化。无逻辑修改时，保留原数据库字节。
            changed = [DATABASE] if added or schema_changed else []
            changed += [name for name in (CORPUS, GUIDE)
                        if not filecmp.cmp(data_dir / name, stage / name, shallow=False)]
            if changed:
                _publish(data_dir, stage, changed, journal)
            return UpdateResult(len(added), tuple(changed), removed)
