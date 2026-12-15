"""冻结窗口和模拟模型答卷，断言无线上请求及跨组缓存复用。"""

import asyncio
from contextlib import closing
from types import SimpleNamespace

import pytest

from bpmind.model.prompts import model_snapshot
from bpmind.tools.preference import preference
from kpl_core.dataset import connect

from eval.recommendations import choice, double
from eval.recommendations import responses
from eval.recommendations.scenarios import scenarios


@pytest.fixture(scope="module")
def sample():
    with closing(connect()) as db:
        return choice.prepare(db, "finals")


def test_frozen_inputs_and_real_prefix(sample, monkeypatch):
    scopes, _, _, _, historical, actual = sample
    assert len(historical) == 35
    task = historical[0]
    protocols = [choice.Frozen(arm, scopes) for arm in "ABC"]
    assert len({p.digest(task) for p in protocols} | {responses.key(task)}) == 4
    a, b, c = [p.context(task) for p in protocols]
    assert a.bp_reference is None and b == c
    assert len(b.bp_reference.match_ids) == 8
    assert all(h.hero_id != actual[task.case.game.id] for h in a.history)
    monkeypatch.setenv("BPMIND_CHOICE", "0")
    baseline = asyncio.run(model_snapshot(b))
    assert "choiceEvidence" not in baseline and "bpReference" not in baseline
    monkeypatch.delenv("BPMIND_CHOICE", raising=False)
    snapshot = asyncio.run(model_snapshot(c))
    data = snapshot.pop("choiceEvidence")
    assert baseline == snapshot and data["games"] == 30
    assert data["before"] == "2026-10-10" and data["round"] == 17
    assert len(data["rows"]) == 8 and {r["heroId"] for r in data["rows"]} <= task.case.frequency.keys()
    limited = c.bp_reference.model_copy(update={"match_ids": c.bp_reference.match_ids[:1]})
    assert preference(c.model_copy(update={"bp_reference": limited})) is None
    assert "choiceEvidence" not in asyncio.run(model_snapshot(c, include_candidates=False))


def test_double_and_ban_use_reference_rounds(sample):
    scopes, _, doubles, edges, _, _ = sample
    protocol = choice.Frozen("C", scopes)
    first = doubles[0]
    locked = next(h for h, options in edges[first.case.game.id].items() if options)
    follow = double.follow_up(first, locked)
    a, b = preference(protocol.context(first)), preference(protocol.context(follow))
    assert a["round"] == b["round"] == 16 and b["turns"] == [18, 19]
    assert locked not in {r["heroId"] for r in b["rows"]}
    assert [r["heroId"] for r in a["rows"] if r["heroId"] != locked] == [
        r["heroId"] for r in b["rows"]][:8 - int(locked in {r["heroId"] for r in a["rows"]})]
    with closing(connect()) as db:
        ban = next(scenarios(db, "finals", turn=16))
    assert preference(protocol.context(choice.Task("ban", ban)))["round"] == 14


def test_mock_batches_and_replay(sample, monkeypatch, tmp_path):
    scopes, picks, doubles, edges, history, actual = sample
    subset = ([t for t in picks if t.case.game == picks[0].case.game], doubles[:1])
    monkeypatch.setattr(choice, "prepare", lambda *_: (scopes, *subset, edges, history[:1], actual))
    monkeypatch.setattr(responses, "OUTPUT", tmp_path)
    monkeypatch.setattr(responses.model_store, "current", lambda: SimpleNamespace(
        connection=SimpleNamespace(model="synthetic")))
    seen = []

    async def ask(request, connection, include_choice, usage):
        ctx = request.context
        seen.append((ctx.bp_reference is not None, include_choice))
        usage.update(choice=include_choice, relations=ctx.bp_reference is not None, tokens=12)
        ids = [h.id for h in ctx.legal_heroes]
        if ctx.turn == 18:
            choices = edges[doubles[0].case.game.id]
            ids.sort(key=lambda h: not choices[h])
            ids = [ids[0], next(iter(choices[ids[0]]))]
        return SimpleNamespace(recommendations=[SimpleNamespace(hero_id=h) for h in ids[:3]])

    monkeypatch.setattr(choice, "analyze", ask)
    args = SimpleNamespace(run="mock", split="finals", live=True, limit=None)
    result = asyncio.run(choice.run(args))
    assert set(seen) == {(False, False), (True, False), (True, True)}
    assert result["C"]["mean_tokens"] == 12 and result["C"]["double"][1] == 1
    args.live = False
    assert asyncio.run(choice.run(args)) == result
