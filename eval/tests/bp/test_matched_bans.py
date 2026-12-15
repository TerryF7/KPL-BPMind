"""核对同一英雄在两场的可用状态、双向权重和缺失对照。"""

from contextlib import closing
from dataclasses import replace

import pytest

from kpl_core.dataset import connect

from eval.bp import matched_bans as study


def opening(pool, spent, bans):
    return study.Opening(frozenset(spent), dict.fromkeys(pool, 0.1), dict.fromkeys(pool, 0.1), frozenset(bans))


def test_both_directions_are_required_and_heroes_unavailable_in_either_match_are_removed():
    left = opening("abcdef", "abef", "abf")
    right = opening("abcde", "ce", "a")
    # 两人同向、一人反向。e 两场都已消耗，f 在另一场不能禁。
    x = study.compare(left, right)
    assert x == study.compare(right, left)
    assert x["heroes"] == 3 and x["exclusive"] == 0.5 and x["shared"] == 0.25
    assert x["gap"] == x["above_frequency"] == 0.25
    assert study.compare(left, opening("abcde", "e", "a")) is None
    assert study.compare(left, left) is None
    with pytest.raises(ValueError, match="不符"):
        study.compare(left, replace(right, depletion={"new": 0.2}))


def test_observations_are_weighted_by_pair_not_number_of_heroes():
    a = opening("ab", "a", "a")
    b = opening("ab", "b", "b")
    good = study.compare(a, b)
    bad = study.compare(replace(a, actual=frozenset("b")), replace(b, actual=frozenset("a")))
    rows = [{"source": "s1", "window": "w", **good}]*3 + [{"source": "s2", "window": "w", **bad}]
    result = study.summary(rows)
    assert result["positive"] == result["negative"] == 1
    assert result["gap"]["mean"] == 0 and result["gap"]["n"] == 2
    assert result["gap_windows"]["ci95"] is None


def test_same_group_subset_and_side_coverage_are_distinct_from_independent_sample_size():
    with closing(connect()) as db:
        finals = study.evaluate(db, "finals")
        replication = study.evaluate(db, "replication")
    assert finals["overall"]["gap"]["n"] == finals["scheduled_pairs"] == 4
    assert finals["overall"]["heroes"] == 201 and finals["missing_direction"] == 1
    assert finals["overall"] == finals["same_group"]
    assert replication["overall"]["pairs"] == 8 and replication["same_group"]["pairs"] == 7
