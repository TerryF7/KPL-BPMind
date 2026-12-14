"""独立重建一届复盘库，核对问答数字、方向、对照组和缺失行为。"""

import sqlite3
from contextlib import closing

import pytest

from analytics.report import build
from bpmind.history import tournament
from bpmind.history.tournament import LookupProblem, query


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    path = tmp_path_factory.mktemp("analytics") / "full"
    build(path, "20260004", 0)
    return path / "events.sqlite3"


@pytest.fixture(autouse=True)
def use_report(report, monkeypatch):
    monkeypatch.setattr(tournament, "_snapshot", lambda: report)


def counts(result):
    return [(row.numerator, row.denominator) for row in result.facts]


def test_overview_and_hero():
    overview = query("1", None, "event")
    assert overview.leagueId == "20260004"
    assert counts(overview)[-2:] == [(140, 244), (104, 244)]
    hero = query("2", "2026年总", "hero", hero="鲁班大师", turn=5)
    assert counts(hero)[3] == (24, 24)
    assert counts(hero)[-1] == (24, 24)
    assert len(query("1", "20260004", "hero", hero=None, turn=None).facts) == 10


@pytest.mark.parametrize("candidate,context,turn,expected", [
    ("钟馗", "enemy", 6, [(13, 21), (8, 112), (10, 22)]),
    ("艾琳", "own", 7, [(37, 39), (4, 143), (26, 47)]),
])
def test_selection_vs_outcome(candidate, context, turn, expected):
    stats = query("pair", "2026年度总决赛", "relations", trigger="盾山",
                  candidate=candidate, context=context, turn=turn)
    assert counts(stats)[:3] == expected
    assert any("不能证明克制" in note for note in stats.notes)


def test_team_player_and_missing_scope():
    team = query("1", None, "team", team="狼队")
    assert counts(team)[:2] == [(6, 10), (25, 49)]
    player = query("2", None, "player", player="梓墨", team="WB", hero="曹操")
    assert counts(player)[3:] == [(9, 11), (11, 26)]
    with pytest.raises(LookupProblem, match="核对"):
        query("3", None, "player", player="梓墨", team="狼队", hero=None)
    with pytest.raises(LookupProblem, match="指定一届"):
        query("4", "夏季赛", "event")
    with pytest.raises(LookupProblem):
        query("5", None, "hero", hero="' OR 1=1 --", turn=None)
    with pytest.raises(LookupProblem):
        query("6", "2026年夏季赛", "event")


def test_partial_and_wrong_sources(report, tmp_path, monkeypatch):
    path = tmp_path / "quick.sqlite3"
    monkeypatch.setattr(tournament, "_snapshot", lambda: path)
    with pytest.raises(LookupProblem, match="缺少"):
        query("1", None, "event")
    assert not path.exists()
    with closing(sqlite3.connect(report)) as src, closing(sqlite3.connect(path)) as db:
        src.backup(db)
        db.execute("DROP TABLE conditions")
        db.execute("UPDATE heroes SET available_first=0,eligible_first_picks=0 WHERE name='鲁班大师'")
        db.execute("UPDATE players SET player='合成同名' WHERE player IN ('梓墨','一诺')")
        db.commit()
        with pytest.raises(LookupProblem, match="唯一匹配"):
            query("name", None, "player", player="合成同名", team=None, hero=None)
        assert "精简" in query("2", None, "event").notes[-1]
        assert query("3", None, "hero", hero="鲁班大师", turn=None).facts[3].value == "无有效分母"
        db.execute("UPDATE source SET sha256='wrong'")
        db.commit()
        with pytest.raises(LookupProblem, match="不匹配"):
            query("4", None, "event")
