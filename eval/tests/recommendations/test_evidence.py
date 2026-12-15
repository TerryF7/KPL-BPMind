"""用合成题核实分母、摇摆位、弃答和引用数值的约束。"""

import asyncio
import json
from contextlib import closing
from types import SimpleNamespace

import pytest

from kpl_core.dataset import connect

from eval.recommendations import responses
from eval.recommendations.evidence import (
    CitedReply, EvidenceProtocol, Question, check, grade, perturbations, questions, target,
)
from eval.shared.estimates import mean


def controls(tasks):
    output = {}
    for policy in ("abstain", "invent", "copy", "recompute"):
        replies, first = {}, {}
        for q in tasks:
            hero, facts = target(q)
            if policy == "abstain":
                hero, facts = None, None
            if policy == "copy":
                hero, facts = first.setdefault(q.game, (hero, facts))
            if policy == "invent" and facts:
                facts[0] += 1
            replies[EvidenceProtocol.digest(q)] = CitedReply(
                status="ok", ids=[hero] if hero else [], facts=facts or [None] * 4, ms=0,
            )
        rows = grade(tasks, replies)
        output[policy] = {k: mean([r[k] for r in rows if r[k] is not None])
                          for k in ("decision", "cited", "abstain", "changed_both", "missing_abstain", "complete")}
    return output


def fake():
    # 第一个候选同场次数最多，第二个的提升最大。第三个不能补位。
    return Question("observed", "game", "match", "B", "synthetic", {
        "allSides": 20, "anchorSides": 4, "candidates": [
            {"id": "1", "together": 2, "appearances": 8},
            {"id": "2", "together": 1, "appearances": 2},
            {"id": "3", "together": 4, "appearances": 4},
        ],
    }, frozenset({"1", "2"}))


def test_choice_is_a_difference_of_rates_and_incomplete_evidence_requires_abstention():
    q = fake()
    changed, missing = perturbations(q)
    assert target(q) == ("2", [1, 4, 2, 20])
    assert target(changed) == ("1", [1, 4, 2, 20])
    assert target(missing) == (None, None)
    bad = CitedReply(status="ok", ids=["2"], facts=[2, 4, 2, 20], ms=1)
    assert check(q, bad)["decision"] == 1 and check(q, bad)["exact"] == 0
    assert check(missing, CitedReply(status="timeout", ids=[], ms=25000))["abstain"] == 0
    q.payload["candidates"][0]["appearances"] = 7
    assert target(q) == (None, None)  # equal uplift
    q.payload["candidates"][0]["appearances"] = 11
    q.payload["candidates"][1]["appearances"] = 6
    assert target(q) == (None, None)  # no positive uplift


def test_real_panels_do_not_include_answers_identities_or_outcomes():
    with closing(connect()) as db:
        items, _ = questions(db, "development")
    for q in items:
        assert set(q.payload) == {"redPicks", "anchorId", "anchorSides", "allSides", "candidates"}
        assert q.game not in json.dumps(q.payload)
        assert q.payload["anchorId"] in {h["id"] for h in q.payload["redPicks"]}
        assert len(q.fitting) == 3
        for row in q.payload["candidates"]:
            assert set(row) == {"id", "name", "lanes", "together", "appearances"}
            if row["together"] is not None:
                assert 0 <= row["together"] <= min(row["appearances"], q.payload["anchorSides"])
    result = controls(items)
    assert result["invent"]["decision"] == 1 and result["invent"]["cited"] == 0
    assert result["copy"]["changed_both"] == 0
    assert result["recompute"]["complete"] == 1


def test_cached_numbers_are_bound_to_the_evidence_table(tmp_path, monkeypatch):
    q = fake()
    path = tmp_path / "evidence.json"

    async def answer(question, connection):
        return CitedReply(status="ok", ids=["2"], ms=1, facts=[1, 4, 2, 20])

    monkeypatch.setattr(EvidenceProtocol, "ask", answer)
    monkeypatch.setattr(responses.model_store, "current",
                        lambda: SimpleNamespace(connection=SimpleNamespace(model="fake")))
    live = asyncio.run(responses.collect([q], path, protocol=EvidenceProtocol, live=True))
    assert responses.read_batch([q], path, EvidenceProtocol) == ("fake", live[1])
    q.payload["allSides"] = 22
    with pytest.raises(ValueError, match="批次"):
        responses.read_batch([q], path, EvidenceProtocol)
