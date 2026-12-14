"""用模拟发布件验证 GitHub 获取、缓存、只读回退和失败保护。"""

import hashlib
import io
from urllib.error import URLError

import pytest

from kpl_core import dataset
from scripts import check_kpl

DATA = b"compact"


@pytest.fixture
def database(tmp_path, monkeypatch):
    path = tmp_path / dataset.ASSET
    path.write_bytes(DATA)
    monkeypatch.setattr(dataset, "SIZE", len(DATA))
    monkeypatch.setattr(dataset, "SHA256", hashlib.sha256(DATA).hexdigest())
    monkeypatch.setattr(dataset, "RELEASE", tmp_path)
    monkeypatch.delenv("KPL_DATASET_PATH", raising=False)
    monkeypatch.setattr(dataset, "urlopen", lambda *a, **kw: pytest.fail("不应联网"))
    return path


def test_read_only_check(database, monkeypatch, capsys):
    before = database.stat()
    monkeypatch.setattr("sys.argv", ["check_kpl.py", "--database", str(database)])
    check_kpl.main()
    assert "v0.3.0" in capsys.readouterr().out
    monkeypatch.setenv("KPL_DATASET_PATH", "~missing_kpl_user/kpl-data.sqlite3")
    assert dataset.resolve_database() == database
    after = database.stat()
    assert (before.st_ino, before.st_mtime_ns) == (after.st_ino, after.st_mtime_ns)


def test_missing_file_stays_missing(database):
    database.unlink()
    with pytest.raises(ValueError, match="kpl-data.sqlite3"):
        dataset.check(database)
    assert not database.exists()


def test_wrong_version_is_not_replaced_by_check(database):
    database.write_bytes(b"wrong")
    with pytest.raises(ValueError, match="SHA-256"):
        dataset.check(database)
    assert database.read_bytes() == b"wrong"


def test_symlink_is_rejected(database):
    link = database.with_name("link.sqlite3")
    link.symlink_to(database)
    with pytest.raises(ValueError, match="普通文件"):
        dataset.check(link)


def test_fresh_checkout_creates_cache_only_when_downloading(database, monkeypatch):
    empty = database.parent / ".cache" / "kpl-dataset"
    monkeypatch.setattr(dataset, "RELEASE", empty)
    assert dataset.check(database) == "0.3.0"
    assert not empty.exists()
    monkeypatch.setattr(dataset, "urlopen", lambda *a, **kw: io.BytesIO(DATA))
    assert dataset.resolve_database() == empty / dataset.ASSET
    assert (empty / dataset.ASSET).read_bytes() == DATA


def test_unwritable_cache_can_still_use_local_database(database, monkeypatch):
    # 以普通文件代替父目录，稳定模拟无法创建缓存的情况。
    monkeypatch.setattr(dataset, "RELEASE", database / "cache")
    monkeypatch.setenv("KPL_DATASET_PATH", str(database))
    assert dataset.resolve_database() == database
    assert database.read_bytes() == DATA


def test_download_precedes_manual_fallback_and_repairs_stale_cache(database, monkeypatch):
    database.unlink()
    local = database.with_name("local.sqlite3")
    local.write_bytes(DATA)
    monkeypatch.setenv("KPL_DATASET_PATH", str(local))
    calls = []

    def fetch(url, timeout):
        assert timeout > 0
        assert url == "https://github.com/TerryF7/KPL-Dataset/releases/download/v0.3.0/kpl-data.sqlite3"
        calls.append(url)
        return io.BytesIO(DATA)

    monkeypatch.setattr(dataset, "urlopen", fetch)
    assert dataset.resolve_database() == database
    assert database.read_bytes() == DATA
    assert dataset.resolve_database() == database
    assert len(calls) == 1
    database.write_bytes(b"damaged")
    assert dataset.resolve_database() == database
    assert database.read_bytes() == DATA and len(calls) == 2


@pytest.mark.parametrize("response", [None, b"cut", b"corrupt", b"too long"])
def test_failed_download_only_uses_verified_local_file(database, monkeypatch, response):
    database.write_bytes(b"old")
    local = database.with_name("local.sqlite3")
    local.write_bytes(DATA)
    monkeypatch.setenv("KPL_DATASET_PATH", str(local))
    files = set(database.parent.iterdir())

    def fetch(*args, **kwargs):
        if response is None:
            raise URLError("offline")
        return io.BytesIO(response)

    monkeypatch.setattr(dataset, "urlopen", fetch)
    assert dataset.resolve_database() == local
    assert database.read_bytes() == b"old" and local.read_bytes() == DATA
    assert set(database.parent.iterdir()) == files
    local.write_bytes(b"invalid")
    with pytest.raises(OSError, match="本地.*SHA-256"):
        dataset.resolve_database()
    assert local.read_bytes() == b"invalid"


def test_no_download_or_fallback_fails_without_creating_a_cache(database, monkeypatch):
    database.unlink()
    monkeypatch.setattr(dataset, "urlopen", lambda *a, **kw: io.BytesIO(b""))
    with pytest.raises(OSError, match="KPL_DATASET_PATH"):
        dataset.connect()
    assert not list(database.parent.iterdir())
