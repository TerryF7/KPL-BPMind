"""排序支持部分名单、名次同分以及和末选题独立构造的可行池。"""

from contextlib import closing
from itertools import permutations
from statistics import fmean

import pytest

from kpl_core.dataset import connect

from eval.recommendations.pick import experiments
from eval.recommendations.ranking import concordance, evaluate_choice, indices, original, truncated
from eval.recommendations.responses import Reply


def test_expectation_of_ties_crossing_the_cut_and_reversing_two_choices():
    scores = {"a": 3, "b": 2, "c": 2, "d": 2, "e": 1}
    for k in range(1, 7):
        for h in scores:
            expected = fmean(concordance(tuple(scores), h, ("a", *p, "e")[:k])
                             for p in permutations("bcd"))
            assert truncated(scores, h, k) == pytest.approx(expected)
        assert truncated(dict.fromkeys(scores, 1), "b", k) == pytest.approx(0.5)
    assert concordance(tuple(scores), "a", ["a"]) == 1
    assert concordance(tuple(scores), "a", ["outside"]) == 0.5
    assert concordance(tuple(scores), "a", ["b", "c", "d", "e"]) == 0
    with pytest.raises(ValueError):
        concordance(tuple(scores), "a", ["a", "a"])


def test_scorable_masks_are_paired_using_only_visible_allies():
    with closing(connect()) as db:
        index = indices(db, "development")
        tasks, _ = experiments(db, "development")
    samples = [original(index, t.case) for t in tasks if t.label == "original"]
    assert 0 < sum(not q.reason for q, _ in samples) <= len(samples)
    for q, counts in samples:
        if q.reason:
            continue
        bad = evaluate_choice(q, counts, Reply(status="invalid", ids=[], ms=50))
        assert bad["fallback_gain"] == 0 and "model" not in bad
        chosen = [q.hidden] + [h for h in q.board.choices if h != q.hidden][:2]
        row = evaluate_choice(q, counts, Reply(status="ok", ids=chosen, ms=5))
        assert row["exposed"] == row["model"] == row["list_fit"] == 1
