"""独立重建一届复盘库，核对问答数字、方向、对照组和缺失行为。"""

import sqlite3
from contextlib import closing

import pytest

from analytics import web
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
    monkeypatch.setattr(tournament, "_snapshots", lambda: [(report, "full")])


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
    monkeypatch.setattr(tournament, "_snapshots", lambda: [(path, "web")])
    with pytest.raises(LookupProblem, match="缺少"):
        query("1", None, "event")
    assert not path.exists()
    with closing(sqlite3.connect(web.web_snapshot())) as src, closing(sqlite3.connect(path)) as db:
        src.backup(db)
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


@pytest.mark.parametrize("statement", [
    "UPDATE source SET model_version=0",
    "UPDATE source SET analytics_version=0",
    "UPDATE source SET sha256='wrong'",
    "UPDATE events SET series=0",
    "UPDATE events SET games=0",
    "DELETE FROM events",
    "DROP TABLE turns",
])
def test_invalid_full_falls_back_to_verified_web(report, tmp_path, monkeypatch, statement):
    path = tmp_path / "invalid.sqlite3"
    with closing(sqlite3.connect(report)) as src, closing(sqlite3.connect(path)) as db:
        src.backup(db)
        db.execute(statement)
        db.commit()
    snapshot = web.web_snapshot()
    monkeypatch.setattr(tournament, "_snapshots", lambda: [(path, "full"), (snapshot, "web")])
    monkeypatch.setattr(web, "web_snapshot", lambda: pytest.fail("查询不得构建快照"))
    answer = query("id", None, "event")
    assert answer.leagueId == "20260004" and "精简" in answer.notes[-1]
    assert counts(answer)[-1] == (104, 244)


def test_unversioned_report_cannot_supply_all_years(report, tmp_path, monkeypatch):
    old = tmp_path / "old.sqlite3"
    with closing(sqlite3.connect(report)) as src, closing(sqlite3.connect(old)) as db:
        src.backup(db)
        db.execute("CREATE TABLE old AS SELECT version,sha256,draws FROM source")
        db.execute("DROP TABLE source")
        db.execute("ALTER TABLE old RENAME TO source")
        db.commit()
    monkeypatch.setattr(tournament, "_snapshots", lambda: [(old, "full")])
    with pytest.raises(LookupProblem, match="不匹配"):
        query("id", None, "event")


@pytest.mark.parametrize("start,relative,anchor,expected", [
    ("20260003", "previous", "20260003", "20250002"),
    ("20250002", "previous", "20250002", "20240002"),
    ("夏季赛", "previous", "20250002", "20240002"),
    ("20260004", "previous", "20260004", "20250003"),
    ("20220001", "previous", "20220001", "202100201"),
    ("202100201", "previous", "202100201", "20200001"),
    ("20200001", "previous", "20200001", "20190001"),
    ("2019 年 KPL 秋季赛", None, None, "20190004"),
    ("夏季赛", "latest", None, "20260003"),
])
def test_edition_by_family_and_end_time(monkeypatch, start, relative, anchor, expected):
    monkeypatch.setattr(tournament, "_snapshots", lambda: [(web.web_snapshot(), "web")])
    result = query("id", start, "event", relative=relative, anchor=anchor)
    assert result.scope.leagueId == result.leagueId == expected


@pytest.mark.parametrize("start", [None, "20220002", "20210021", "20190001"])
def test_unknown_or_absent_prior_edition_does_not_default_to_latest(start):
    with pytest.raises(LookupProblem, match="参照|未找到"):
        query("id", start, "event", relative="previous")


def test_match_only_team_in_web_review(monkeypatch):
    monkeypatch.setattr(tournament, "_snapshots", lambda: [(web.web_snapshot(), "web")])
    team = query("id", "20190002", "team", team="ESG")
    assert team.scope.team == "series-report-411791"
    assert counts(team)[:2] == [(0, 1), (0, 4)]
    player = next(p for p in web.read("20190002")["players"] if p["team"] == team.scope.team)
    result = query("id", "20190002", "player", team=team.scope.team, player=player["player"], hero=None)
    assert result.scope.team == team.scope.team
    assert any("仅限本场" in note for note in result.notes)


def test_scopes_use_resolved_identifiers():
    hero = query("id", None, "hero", hero="鲁班大师", turn=5).scope
    assert (hero.hero, hero.turn) == ("525", 5)
    player = query("id", None, "player", team="WB", player="梓墨", hero="曹操").scope
    assert (player.player, player.team, player.hero) == ("梓墨", "10003", "128")
    team = query("id", None, "team", team="WB").scope
    assert team.team == player.team
    pair = query("id", None, "relations", trigger="盾山", candidate="钟馗", context="enemy", turn=6).scope
    assert (pair.trigger, pair.candidate, pair.context, pair.turn) == ("509", "175", "enemy", 6)
