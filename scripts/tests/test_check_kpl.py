"""本地检查不得改写或补建比赛库。"""

import hashlib
import json

import pytest

from scripts import check_kpl


@pytest.fixture
def database(tmp_path, monkeypatch):
    path = tmp_path / "kpl-data.sqlite3"
    path.write_bytes(b"example")
    manifest = {"version": "1.0.0", "sha256": {path.name: hashlib.sha256(b"example").hexdigest()}}
    (tmp_path / "kpl-release.json").write_text(json.dumps(manifest))
    monkeypatch.setattr(check_kpl, "RELEASE", tmp_path)
    return path


def test_read_only_check(database):
    before = database.stat()
    assert check_kpl.check(database) == "1.0.0"
    after = database.stat()
    assert (before.st_ino, before.st_mtime_ns) == (after.st_ino, after.st_mtime_ns)


def test_missing_file_stays_missing(database):
    database.unlink()
    with pytest.raises(ValueError, match="kpl-data.sqlite3"):
        check_kpl.check(database)
    assert not database.exists()


def test_wrong_version_is_not_replaced(database):
    database.write_bytes(b"wrong")
    with pytest.raises(ValueError, match="SHA-256"):
        check_kpl.check(database)
    assert database.read_bytes() == b"wrong"


def test_symlink_is_rejected(database):
    link = database.with_name("link.sqlite3")
    link.symlink_to(database)
    with pytest.raises(ValueError, match="普通文件"):
        check_kpl.check(link)


@pytest.mark.parametrize("manifest", [{}, {"version": None, "sha256": {"kpl-data.sqlite3": "bad"}},
                                      {"version": "1.0.0", "sha256": {"kpl-data.sqlite3": "bad"}}])
def test_invalid_manifest(database, manifest):
    (database.parent / "kpl-release.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="版本清单"):
        check_kpl.check(database)
