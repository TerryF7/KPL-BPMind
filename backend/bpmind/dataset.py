"""前端、历史查询、评估和赛后导出共用的 KPL 精简版。只依赖 Python 标准库。"""

import hashlib
import logging
import os
import sqlite3
from functools import lru_cache
from http.client import HTTPException
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from urllib.request import urlopen

RELEASE = Path(__file__).resolve().parents[2] / ".cache/kpl-dataset"
ASSET = "kpl-data.sqlite3"
VERSION = "0.2.1"
SIZE = 45_760_512
SHA256 = "daf07e4651b7eb709b52c24913b4bee0ded90fcee877dc1f365fa705e4d8efc2"
GITHUB = "https://github.com/TerryF7/KPL-Dataset/releases/download"
_lock = Lock()


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def check(database):
    """只读核验，显式提供的文件永不改写。"""
    if database.is_symlink() or not database.is_file():
        raise ValueError(f"请提供 KPL v{VERSION} 精简版 SQLite 普通文件 {database}")
    if database.stat().st_size != SIZE or digest(database) != SHA256:
        raise ValueError(f"{database} 的大小或 SHA-256 与 KPL v{VERSION} 精简版不符")
    return VERSION


def _download(cache):
    url = f"{GITHUB}/v{VERSION}/{ASSET}"
    if cache.is_symlink():
        raise ValueError(f"缓存路径不能是符号链接 {cache}")
    cache.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=cache.parent) as temp:
        staged = Path(temp) / ASSET
        with urlopen(url, timeout=10) as response, staged.open("wb") as stream:
            remaining = SIZE
            while chunk := response.read(min(1024 * 1024, remaining + 1)):
                remaining -= len(chunk)
                if remaining < 0:
                    raise ValueError("下载文件超过精简版的预期大小")
                stream.write(chunk)
        check(staged)
        staged.replace(cache)


def _stamp(path):
    try:
        stat = path.lstat()
        return stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns
    except OSError:
        return None


@lru_cache(maxsize=1)
def _prepare(cache, local, _stamps):
    # 进程内复用已校验的选择，缓存或回退文件变动后重新检查。
    try:
        check(cache)
        return cache
    except (ValueError, OSError):
        pass
    try:
        _download(cache)
        return cache
    except (OSError, HTTPException, ValueError) as error:
        problem = f"无法获取 GitHub 上的 KPL v{VERSION} 精简版（{error}）"
    if local is None:
        raise OSError(f"{problem}。请检查网络，或用 KPL_DATASET_PATH 指定本地 {ASSET}。")
    try:
        check(local)
    except (ValueError, OSError) as error:
        raise OSError(f"{problem}，本地文件也不可用（{error}）") from error
    logging.getLogger(__name__).warning("%s，使用已校验的本地文件 %s", problem, local)
    return local


def resolve_database():
    """先复用已校验的 GitHub 缓存。下载失败时才使用用户提供的同版精简库。"""
    cache = RELEASE / ASSET
    path = os.environ.get("KPL_DATASET_PATH")
    local = Path(os.path.expanduser(path)).absolute() if path else None
    with _lock:
        stamps = _stamp(cache), _stamp(local) if local else None
        return _prepare(cache, local, stamps)


def connect(path=None):
    database = resolve_database() if path is None else path
    conn = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn
