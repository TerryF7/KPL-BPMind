"""真实题面、事实独立性及回放边界。"""

from collections import Counter
from contextlib import closing

import pytest
from kpl_core import dataset

from eval.agent.cases import replay, review
from eval.datasets.cohorts import cohorts
from eval.recommendations.options import finishers


def test_review_facts_and_followups(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("题库生成不应调用被测路由、历史查询或网络")

    monkeypatch.setattr(dataset, "_download", forbidden)
    monkeypatch.setattr("bpmind.history.tournament.query", forbidden)
    monkeypatch.setattr("bpmind.services.routing.plan_turn", forbidden)
    tasks = {c.id: c.turns for c in review.cases()}
    assert {t.tool for turns in tasks.values() for t in turns if t.scope} == set(review.TOOLS)
    event, previous = tasks["review-event"]
    assert event.facts == {"系列赛": "54", "普通局": "238", "巅峰对决": "6"}
    assert previous.facts["普通局"] == "233"
    assert previous.scope == {"leagueId": "20250003", "topic": "event"}
    assert previous.allowed == ["get_event_stats"]
    team, player = tasks["review-team"]
    assert player.scope["team"] == team.scope["team"] and player.facts["普通局英雄池"] == "12"
    mixed, reset = tasks["review-mixed"]
    assert reset.tool == "list_legal_heroes"
    assert mixed.route == "mixed" and mixed.recommendation
    assert mixed.facts == {"钟馗 对阵 盾山 胜率": "10/22（45.5%）"}


def test_replay_never_exposes_future_pick_or_full_history():
    tasks = replay.cases()
    assert len(tasks) == len({c.id for c in tasks}) == 105
    assert Counter(c.id.rsplit("-", 1)[-1] for c in tasks) == {"pool": 35, "fit": 35, "relations": 35}
    with closing(dataset.connect(dataset.RELEASE / dataset.ASSET)) as db:
        batch, = cohorts(db, "finals")
        target = {g.id: g for g in batch.target}
        team_a = {g.match: g.blue for g in batch.target if g.number == 1}
        reference = {g.match for g in batch.reference}
        assert len(reference) == 8 and len(batch.reference) == 30
        assert not reference.intersection(g.match for g in batch.target)
        for task in tasks:
            _, gid, kind = task.id.split("-")
            turn, = task.turns
            position = turn.context
            assert position.turn == 20 and position.game == target[gid].number
            assert (position.team == "A") == (target[gid].red == team_a[target[gid].match])
            ref = position.bp_reference
            assert not ref.live and set(ref.match_ids) == reference
            assert ref.before == ref.decision_date == "2026-10-10"
            assert ref.start == "2026-10-06" and ref.league_id == "20260004"
            actions = [r[0] for r in db.execute(
                "SELECT hero_id FROM bp_actions WHERE game_id=? ORDER BY turn_number,hero_id", (gid,))]
            assert [h.hero_id for h in position.history] == actions[:19]
            assert actions[-1] not in actions[:19]
            assert gid not in position.model_dump_json() and gid not in turn.question
            if kind == "fit":
                ids = finishers(position)
                if ids is None:
                    assert turn.contains == ["分路资料不足"]
                else:
                    assert set(turn.contains[1:]) == {h.name for h in position.legal_heroes if h.id in ids}
            if kind == "relations":
                assert turn.allowed == ["get_bp_relations"] and turn.reference_games == 30
                assert turn.args["hero"] in {h.hero for h in position.history if h.kind == "pick"}


def test_no_network_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(dataset, "RELEASE", tmp_path)
    for module in (review, replay):
        with pytest.raises(ValueError, match="SQLite"):
            module.cases()


def test_review_requires_full_snapshot(monkeypatch):
    monkeypatch.setattr(review, "full_candidates", lambda: iter(()))
    with pytest.raises(ValueError, match="全量赛事报告"):
        review.cases()
