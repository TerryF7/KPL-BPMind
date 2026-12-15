"""按时间与分组固定配对，验证不会复用一场的题目和复核权重。"""

from collections import Counter
from contextlib import closing
from dataclasses import replace
from statistics import fmean
from types import SimpleNamespace

import pytest

from kpl_core.dataset import connect

from eval.bp import paired_series as study
from eval.datasets.cohorts import cohorts
from eval.datasets.records import draft
from eval.recommendations.minimax import labels


@pytest.mark.parametrize(("split", "days"), [("development", 10), ("replication", 8), ("finals", 4)])
def test_pairs_are_independent_within_a_day_and_labels_never_pool_extra_series(split, days):
    with closing(connect()) as db:
        batches = cohorts(db, split)
        schedule = {g.match: g for b in batches for g in b.target if g.number == 1}
        paired, sample, skipped = study.plan(batches)
        assert len(paired) == len(sample) == len({r["day"] for r in sample}) == days
        assert skipped == int(split == "development")
        assert not any(b.overlaps.intersection(paired.items()) for b in batches)
        assert len(set(paired.values())) == days and not paired.keys() & set(paired.values())
        data = labels(db, batches, pairs=paired)
        assert data.keys() == paired.keys()
        for left, right in paired.items():
            a, b = schedule[left], schedule[right]
            assert a.start < b.start and a.start[:10] == b.start[:10]
            assert not {a.blue, a.red} & {b.blue, b.red}
            games = [g for batch in batches for g in batch.target if g.match == right]
            assert data[left][2] == len(games)
            assert data[left][1] == Counter(h for g in games for s in draft(db, g.id).picks for h in s)
        mid = next(iter(paired))
        with pytest.raises(ValueError, match="分离"):
            labels(db, batches, pairs={mid: mid})


def test_pair_selection_uses_group_before_distance_and_never_reuses_a_team():
    with closing(connect()) as db:
        original = cohorts(db, "finals")[0].target[0]
    def event(n, group, team):
        return replace(original, match=str(n), start=f"2026-10-10 {n}:00:00",
                       blue=team, red=f"other-{n}", blue_group=group, red_group=group)
    one, two, three = event(14, "A", "a"), event(17, "B", "b"), event(20, "A", "c")

    def plan(*games):
        return study.plan([SimpleNamespace(key="window", target=games, overlaps=set())])

    assert plan(three, two, one)[0] == {"14": "20"}
    assert plan(one, two, replace(three, blue="a"))[0] == {"14": "17"}
    assert plan(one, replace(two, blue="a")) == ({}, [], 1)
    overlap = SimpleNamespace(key="window", target=[one, two], overlaps={("14", "17")})
    assert study.plan([overlap]) == ({}, [], 1)


def test_equal_pair_weight_and_leave_one_out_range():
    def observation(mid, gid, v):
        return {"match": mid, "game": gid, "value": v}

    sample = [{"source": x, "window": "w"} for x in ("a", "b", "c")]
    rows = [observation("a", 1, 2), observation("a", 1, 4), observation("a", 2, 7),
            observation("b", 3, -2), observation("c", 4, None)]
    result = study.by_pair(rows, "value", sample)
    assert result["games"] == 3 and result["pairs"] == 2
    assert result["effect"]["mean"] == fmean([5, -2])
    assert result["windows"]["ci95"] is None and result["leave_one_out"] == [-2, 5]
    with pytest.raises(ValueError, match="未事先配对"):
        study.by_pair(rows, "value", sample[1:])
