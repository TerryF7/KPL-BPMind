"""小型合成局面对照穷举，真实局核查跨场标签隔离。"""

from collections import Counter
from contextlib import closing
from itertools import combinations
from math import inf
from random import Random

import pytest

from kpl_core.dataset import connect
from kpl_core.rules import blocked_by_pick

from eval.datasets.cohorts import cohorts
from eval.datasets.records import draft
from eval.recommendations.minimax import exact, labels, residuals


def enumerate_moves(red, blue, counts, banned=None):
    result = {}
    for first, partners in red.items():
        last = partners - {banned}
        if first == banned or not last:
            continue
        outcomes = []
        for a, b in combinations(blue, 2):
            if b not in blue[a] or banned in (a, b) or blocked_by_pick(first).intersection((a, b)):
                continue
            final = last - blocked_by_pick(a) - blocked_by_pick(b)
            outcomes.append(min((counts[a] + counts[b] - counts[first] - counts[h] for h in final),
                                default=inf))
        result[first] = max(outcomes, default=-inf)
    return result


def test_compact_search_agrees_with_exhaustive_play_including_forced_positions():
    rng = Random(47)
    pool = ["1", "2", "3", "4", "5", "581", "582", "583"]

    def graph():
        data = {h: set() for h in rng.sample(pool, rng.randint(2, len(pool)))}
        for x, y in combinations(data, 2):
            if y not in blocked_by_pick(x) and rng.randrange(2):
                data[x].add(y)
                data[y].add(x)
        return data

    for _ in range(50):
        red, blue = graph(), graph()
        counts = Counter({h: rng.randrange(5) for h in pool})
        assert exact(red, blue, 17, counts) == enumerate_moves(red, blue, counts)
        assert exact(red, blue, 16, counts) == {
            ban: min(enumerate_moves(red, blue, counts, ban).values(), default=inf) for ban in red
        }
    with pytest.raises(ValueError):
        exact(red, blue, 18, counts)


def test_reweighting_reoptimizes_the_last_move():
    red = {"1": {"2", "3"}, "2": {"1"}, "3": {"1"}}
    blue = {"4": {"5"}, "5": {"4"}}
    previous = Counter({str(h): 6 - h for h in range(1, 6)})
    peers = Counter({"1": 1, "2": 2, "3": 5, "4": 4, "5": 3})
    assert exact(red, blue, 17, previous)["1"] == (2 + 1) - (5 + 4)
    swapped = exact(red, blue, 17, peers)
    assert swapped["1"] == (4 + 3) - (1 + 5)
    moves = {"hot": "2", "exact": "1"}
    assert residuals(swapped, moves, -1, 5)["exact_gain"] == pytest.approx(3/5)
    with pytest.raises(ValueError):
        residuals(swapped, moves, 1, 0)


def test_peer_labels_exclude_every_game_from_same_series():
    with closing(connect()) as db:
        b = cohorts(db, "finals")[0]
        counts = labels(db, [b])
        assert len(counts) == 8
        for mid, (_, freq, n) in counts.items():
            peers = [g for g in b.target if g.match != mid]
            assert len(peers) == n
            assert freq.total() == n * 10
            assert freq == Counter(h for g in peers for side in draft(db, g.id).picks for h in side)
