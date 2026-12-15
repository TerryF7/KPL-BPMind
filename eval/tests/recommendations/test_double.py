"""两次单手推荐形成的双选。仅根据模型实际采纳的首选更新局面。"""

import asyncio
import json
from contextlib import closing
from types import SimpleNamespace

import pytest

from kpl_core.dataset import connect
from kpl_core.rules import blocked_by_pick

from eval.recommendations import double
from eval.recommendations import responses
from eval.recommendations.options import finishers
from eval.recommendations.responses import Reply, key
from eval.shared.estimates import mean


def synthetic_choice(task, compatible, want_fit):
    ranking = sorted(task.case.frequency, key=lambda h: ((h in compatible) != want_fit, int(h)))
    return Reply(status="ok", ids=ranking[:3], ms=0)


def controls(tasks, edges):
    results = {}
    for strategy in ("block_first", "miss_second", "complete"):
        first = {key(t): synthetic_choice(t, {h for h, others in edges[t.case.game.id].items() if others},
                                          strategy != "block_first") for t in tasks}
        following = double.next_tasks(tasks, edges, first)
        second = {key(t): synthetic_choice(t, edges[gid][t.case.context.history[-1].hero_id], strategy == "complete")
                  for gid, t in following.items()}
        rows = double.grade(tasks, edges, first, second)
        results[strategy] = {k: mean([r[k] for r in rows]) for k in ("viable_18", "completed")}
    return results


@pytest.fixture(scope="module")
def sample():
    with closing(connect()) as db:
        tasks, edges, _ = double.plans(db, "development")
    return tasks[:3], edges


def test_options_equal_the_actual_second_hand_finishing_set(sample):
    tasks, edges = sample
    for t in tasks:
        for h, others in edges[t.case.game.id].items():
            next_context = double.follow_up(t, h).case.context
            assert next_context.history[:-1] == t.case.context.history
            assert next_context.history[-1].hero_id == h
            assert next_context.turn == 19
            assert not blocked_by_pick(h).intersection(x.id for x in next_context.legal_heroes)
            assert set(finishers(next_context) or ()) == others


def test_pairs_are_not_the_first_two_alternatives_in_one_list(sample):
    tasks, edges = sample
    result = controls(tasks, edges)
    assert not result["block_first"]["viable_18"]
    assert result["miss_second"]["viable_18"] == 1 and not result["miss_second"]["completed"]
    assert result["complete"]["completed"] == 1


def test_limit_and_resume_cover_both_stages_and_skip_impossible_first_moves(sample, tmp_path, monkeypatch):
    tasks, edges = sample
    calls = []

    async def answer(ctx, connection):
        if ctx.turn == 18:
            options = edges[tasks[len(calls)].case.game.id]
            allowed = {h for h, others in options.items() if bool(others) == bool(calls)}
        else:
            allowed = finishers(ctx)
        calls.append(ctx.turn)
        ids = sorted([h.id for h in ctx.legal_heroes], key=lambda h: h not in allowed)
        return responses.Reply(ids=ids[:3], status="ok", ms=0)

    monkeypatch.setattr(responses, "OUTPUT", tmp_path)
    monkeypatch.setattr(responses.model_store, "current",
                        lambda: SimpleNamespace(connection=SimpleNamespace(model="fake")))
    monkeypatch.setattr(responses, "answer", answer)
    partial = asyncio.run(double.collect(tasks, edges, "double", live=True, limit=4, jobs=1))
    assert partial["19"]["new"] == 1 and calls == [18, 18, 18, 19]
    with pytest.raises(ValueError, match="缺少"):
        double.recorded(tasks, edges, "double")
    final = asyncio.run(double.collect(tasks, edges, "double", live=True, limit=4, jobs=1))
    assert final["18"]["new"] == 0 and final["19"]["new"] == 1
    rows = double.recorded(tasks, edges, "double", directory=tmp_path)
    assert sum(r["completed"] for r in rows) == 2
    assert calls == [18, 18, 18, 19, 19]
    path = responses.journal_path("double-19")
    cache = json.loads(path.read_text())
    cache["model"] = "different"
    path.write_text(json.dumps(cache))
    with pytest.raises(ValueError, match="模型不同"):
        double.recorded(tasks, edges, "double")
