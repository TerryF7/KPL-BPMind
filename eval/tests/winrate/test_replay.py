from dataclasses import replace

import numpy as np
import pytest

from analytics.models.calibration import Calibration
from analytics.models.draft_signal import Book
from analytics.models.policy import Board, Policy
from analytics.models.rollout import Rollout

from eval.winrate.replay import predict_game
from eval.winrate.schedule import cutoff, schedule
from eval.winrate.turn_metrics import trajectory


@pytest.fixture(scope="module", params=["20190001", "20200001"])
def legacy(request):
    window = next(w for w in schedule() if w.protocol == "recent" and w.league == request.param)
    book = Book.fit(window.reference, cutoff(window), window.league)
    policy = Policy(window.reference, cutoff(window), 8)
    model = Rollout(policy, book, Calibration(0, 1, {"broad": .7, "priority": .6}))
    return window, model


def test_prior_order_and_legacy_replay(legacy):
    window, rollout = legacy
    game = window.target[0]
    rows = predict_game(window, game, rollout, -.1, 16)
    assert len(rows) == 15
    assert sum(r["kind"] == "double" for r in rows) == 3
    assert rows[0]["pre"] != rows[-1]["post"]
    result = trajectory(rows)
    assert result["post"] == rows[-1]["after"]
    assert result["number"] == game.number
    assert all(0 <= r["joint_p"] <= 1 and 0 <= r["joint_brier"] <= 2 for r in rows)
    assert all("same_scorer" in r for r in rows if r["support"])


def test_new_future_and_hidden_labels_cannot_change_turn(legacy):
    window, rollout = legacy
    g = window.target[0]
    current = g.turns[5]
    assert current.kind == "pick" and len(current.heroes) == 2
    changed = replace(g, winner=1-g.winner,
                      turns=(*g.turns[:5], replace(current, heroes=("unknownA", "unknownB")), *g.turns[6:]))
    first = predict_game(window, g, rollout, .3, 16)
    second = predict_game(window, changed, rollout, .3, 16)
    for a, b in zip(first[:6], second[:6], strict=True):
        for key in ("actions", "before", "selected", "gain", "policy", "action_values", "stable"):
            assert a.get(key) == b.get(key)
    assert second[5]["observed"] == "unseen" and second[5]["joint_p"] == 0.


def test_switching_scorer_reuses_every_path(legacy):
    window, rollout = legacy
    board = Board((frozenset(), frozenset()))
    first = rollout.simulate(.2, board, 34, 32)
    stress = rollout.simulate(.2, board, 34, 32, stress=True)
    assert first.actions == stress.actions
    np.testing.assert_array_equal(first.blue, stress.blue)
    assert set(stress.stress) == {"priority", "broad"}


def test_nonadditive_lock_does_not_silently_drop_features(legacy):
    window, rollout = legacy
    book = Book.fit(window.reference, cutoff(window), window.league)
    with pytest.raises(ValueError, match="可加"):
        Rollout(rollout.policy, book, Calibration(0, 1, {"broad_mastery": 1.}))
