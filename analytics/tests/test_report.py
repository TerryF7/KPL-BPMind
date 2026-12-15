import sqlite3
from contextlib import closing

import pytest

from analytics import catalog
from analytics.report import build
from kpl_core.dataset import SHA256, connect


def test_single_event_dashboard_and_source_are_separate(tmp_path):
    output = tmp_path / "out"
    build(output, "20260004", 0)
    with closing(connect(output / "events.sqlite3")) as db:
        source = catalog.check_report(db)
        assert source["scope"] == "20260004"
        assert source["draws"] == 0 and source["model_version"] == catalog.MODEL_VERSION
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
        build(tmp_path / "bad", "20190000", 0)
    assert not (tmp_path / "bad").exists()


def test_2019_qualifier_preserves_games_without_lane_estimates(tmp_path):
    output = tmp_path / "qualifier"
    build(output, "20190002", 0)
    with closing(sqlite3.connect(output / "events.sqlite3")) as db:
        assert db.execute("SELECT games, regular, blind, kpl_teams FROM events").fetchone() == (54, 53, 1, 8)
        assert db.execute("SELECT count(*) FROM coverage").fetchone() == (54,)
        assert db.execute("SELECT count(*) FROM teams").fetchone() == (8,)
        assert db.execute("SELECT sum(picks),sum(blind_picks) FROM heroes").fetchone() == (530, 10)
        assert db.execute("SELECT sum(games), count(usage), count(lane_usage_others), count(usage_smoothed) "
                          "FROM mastery").fetchone() == (210, 0, 0, 0)


@pytest.mark.parametrize("key", ["MODEL_VERSION", "ANALYTICS_VERSION", "SHA256", "VERSION"])
def test_full_paths_follow_dataset_statistics_and_model(key, monkeypatch):
    path = catalog.full_directory()
    assert catalog.full_directory(draws=0) != path != catalog.full_directory("20260004")
    monkeypatch.setattr(catalog, key, "changed")
    assert catalog.full_directory() != path
    with pytest.raises(ValueError):
        catalog.full_directory("../wrong")


def test_discovery_prefers_newest_verified_full(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog, "REPORTS", tmp_path)
    paths = {}
    for draws, day, scope in [(0, 2, catalog.ALL_EVENTS), (500, 1, catalog.ALL_EVENTS),
                             (2, 3, "20260004"), (3, 4, catalog.ALL_EVENTS)]:
        folder = catalog.full_directory(draws=draws)
        folder.mkdir()
        paths[draws] = folder / "events.sqlite3"
        with closing(sqlite3.connect(paths[draws])) as db:
            db.execute("CREATE TABLE source(version,sha256,analytics_version,model_version,draws,scope,generated_at)")
            db.execute("INSERT INTO source VALUES (?,?,?,?,?,?,?)",
                       (catalog.VERSION, SHA256, catalog.ANALYTICS_VERSION, catalog.MODEL_VERSION,
                        100 if draws == 3 else draws, scope, f"2026-01-0{day}T00:00:00+00:00"))
            db.commit()
    assert [p for p, kind in catalog.full_candidates() if kind == "full"] == [paths[0], paths[500]]
