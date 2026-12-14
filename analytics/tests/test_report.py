import sqlite3
from contextlib import closing

import pytest

from analytics.report import build
from kpl_core.dataset import SHA256


def test_single_event_dashboard_and_source_are_separate(tmp_path):
    output = tmp_path / "out"
    build(output, "20260004", 0)
    with closing(sqlite3.connect(output / "events.sqlite3")) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("SELECT sha256 FROM source").fetchone() == (SHA256,)
        assert db.execute("SELECT sum(picks),sum(bans) FROM heroes").fetchone() == (2380, 2380)
        assert db.execute("SELECT count(*) FROM teams").fetchone() == (12,)
        assert db.execute("SELECT count(*) FROM players").fetchone() == (74,)
        assert db.execute("SELECT count(*) FROM coverage").fetchone() == (244,)
        assert db.execute("SELECT count(p05) FROM heroes").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM group_sources").fetchone() == (12,)
        assert db.execute("SELECT count(*) FROM season_kpl WHERE year=2026").fetchone() == (20,)
    assert "鲁班大师" in (output / "summary.md").read_text(encoding="utf-8")
    with pytest.raises(FileExistsError):
        build(output, "20260004", 0)
    with pytest.raises(ValueError):
        build(tmp_path / "bad", "20190001", 0)
    assert not (tmp_path / "bad").exists()
