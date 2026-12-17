"""逐手对照的合成题，不使用赛事文件、连接或外部模型。"""

import asyncio

import pytest

from backend.tests.test_draft_review import turn_request
from bpmind.draft.pair_review import prepare_review, review_route
from eval.agent import records
from eval.agent.pair_review import audit
from eval.agent.pairs import alignment, batch, report, runner, stages


@pytest.mark.parametrize("turn", [6, 8, 18])
def test_continuation_only_uses_local_first_pick_and_leaves_next_window_untouched(turn):
    original = turn_request(turn)
    snapshot = original.model_dump()
    first = prepare_review(original).options[0].hero_ids[0]
    follow = stages.continuation(original)
    assert original.model_dump() == snapshot
    assert follow.context.turn == turn + 1
    assert follow.context.history[-1].hero_id == first
    assert first not in follow.context.shared_pick_ids
    assert first not in {h.id for h in follow.context.legal_heroes}
    prepared = prepare_review(follow)
    audit(follow, prepared)
    assert prepared.options and all(len(o.hero_ids) == 1 for o in prepared.options)
    assert all((o._last_legal is not None) == (turn == 18) for o in prepared.options)
    for hero in original.context.legal_heroes:
        hero.lanes.clear()
    assert stages.continuation(original) is None


def test_turn_harness_replays_routes_and_isolates_simulated_prefixes(monkeypatch, tmp_path):
    monkeypatch.setattr(records, "ANSWERS", tmp_path / "answers")
    monkeypatch.setattr(records, "REPORTS", tmp_path / "reports")
    questions = []
    for turn in range(1, 21):
        request = turn_request(turn, "adaptive", previous=True)
        prepared = prepare_review(request)
        audit(request, prepared)
        route = review_route(turn, "adaptive", prepared)
        questions.append(batch.Question(number=turn, game=turn, turn=turn, prepared=prepared,
                                        dual=route.execution == "dual"))
    current = batch.Batch.create("turns", questions, ["single", "dual"], None, None)
    asyncio.run(runner.collect(current, {h.id: h.name for h in request.roster}))
    stored = batch.read("turns")
    from eval.agent.pairs.replay import replay
    replayed = replay(stored, stored)
    assert replayed["异构双路"][:2] == (20, 40)
    assert replayed["当前自适应"] == replayed["原自适应"]
    with pytest.raises(ValueError, match="题面"):
        replay(stored, stored.model_copy(update={"plan": "different"}))
    assert all(not group["problems"] for group in alignment.audit(stored).values())
    text, stats = report.render(report.groups(stored))
    assert "模拟连选补位" in text and stored.used == 60
    key = "turns · 按需回放"
    assert stats["stages"]["真实窗口合计"][key]["full"] == 17
    assert stats["stages"]["模拟连选补位"][key]["n"] == 3
    assert stats["all"][key]["requests"] == 20 + sum(q.dual for q in questions)
    subset = batch.ban_subset(stored)
    assert [q.number for q in subset.questions] == sorted(stages.BAN_TURNS)
    assert subset.used == 30 and stored.used == 60
    assert report.render(report.groups(subset))[1]["stages"].keys() == {"首轮禁用", "二轮禁用", "真实窗口合计"}
    rerun = subset.model_copy(deep=True, update={"run": "bans"})
    rerun.results["1"]["dual"] = batch.Result.interrupted("dual")
    mixed = report.groups(stored, bans=rerun)
    assert mixed[1].row(questions[0]).ms is None and mixed[1].row(questions[4]).full
    folder = report.write(mixed)
    assert folder.name == "with-bans-bans" and stored.results["1"]["dual"].full
    assert "合并两次采集" in (folder / "report.md").read_text()
    rerun.questions[0].dual = not rerun.questions[0].dual
    with pytest.raises(ValueError, match="分流"):
        report.groups(stored, bans=rerun)
    changed = subset.model_copy(update={"run": "changed", "plan": "different"})
    with pytest.raises(ValueError, match="题面"):
        report.groups(subset, changed)
    with pytest.raises(ValueError, match="未完成"):
        batch.ban_subset(stored.model_copy(update={"results": {}}))


@pytest.mark.parametrize("size,offset", [(10, 0), (20, 1), (30, 20)])
def test_full_draft_sampling_never_silently_unbalances_turns(size, offset):
    with pytest.raises(ValueError, match="20 的倍数"):
        batch.sample(size, offset, all_turns=True)


def test_ban_and_red_last_pick_have_independent_audits():
    request = turn_request(1, previous=True)
    prepared = prepare_review(request)
    prepared.options[0].facts[1].text = "双方争抢点：英雄101。"
    with pytest.raises(ValueError, match="争抢点"):
        audit(request, prepared)
    request = turn_request(19)
    prepared = prepare_review(request)
    prepared.options[0].facts[2].text = "红方末选合法英雄 0 名。"
    with pytest.raises(ValueError, match="末选空间"):
        audit(request, prepared)
