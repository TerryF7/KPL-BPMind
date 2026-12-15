"""一次模型请求返回一个组合，按完整分路匹配独立验收。"""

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


def test_pairs_require_two_compatible_heroes(sample):
    tasks, edges = sample
    for task in tasks:
        options = edges[task.case.game.id]
        first = next(h for h, partners in options.items() if partners)
        partner = next(iter(options[first]))
        for ids, expected in [([first], 0), ([first, first], 0), ([first, partner], 1), ([partner, first], 1)]:
            replies = {key(task): Reply(status="ok", ids=ids, ms=0)}
            row, = double.grade([task], edges, replies)
            assert row["completed"] == expected


def test_one_request_per_pair_and_resume(sample, tmp_path, monkeypatch):
    tasks, edges = sample
    calls = []

    async def answer(ctx, connection):
        options = edges[tasks[len(calls)].case.game.id]
        hero = next(h for h in options if options[h])
        calls.append(ctx.turn)
        return Reply(ids=[hero, next(iter(options[hero]))], status="ok", ms=0)

    monkeypatch.setattr(responses, "OUTPUT", tmp_path)
    monkeypatch.setattr(responses.model_store, "current",
                        lambda: SimpleNamespace(connection=SimpleNamespace(model="fake")))
    monkeypatch.setattr(responses, "answer", answer)
    path = responses.journal_path("double")
    partial, _ = asyncio.run(responses.collect(tasks, path, live=True, limit=2, jobs=1))
    assert partial["new"] == 2 and calls == [18, 18]
    with pytest.raises(ValueError, match="缺少"):
        double.recorded(tasks, edges, "double")
    final, _ = asyncio.run(responses.collect(tasks, path, live=True, jobs=1))
    assert final["new"] == 1 and calls == [18, 18, 18]
    rows = double.recorded(tasks, edges, "double", directory=tmp_path)
    assert sum(r["completed"] for r in rows) == 3
    cache = json.loads(path.read_text())
    next(iter(cache["responses"].values()))["ids"].pop()
    path.write_text(json.dumps(cache))
    with pytest.raises(ValueError, match="缓存"):
        double.recorded(tasks, edges, "double")
