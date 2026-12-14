"""逐轮合法性、盲测边界、同轮无序与手尾的一致性。"""

from datetime import date

import numpy as np
import pytest
from scipy.special import expit

from analytics.models.calibration import Calibration
from analytics.models.draft_signal import Book
from analytics.models.policy import Board, Move, Policy, choices, lanes
from analytics.models.rollout import Rollout


@pytest.fixture(scope="module")
def simulator(finals):
    cutoff = date(2026, 10, 10)
    games = [g for g in finals.drafts if g.end[:10] < cutoff.isoformat()]
    policy = Policy(games, cutoff, 10)
    book = Book.fit(games, cutoff, finals.id)
    return Rollout(policy, book, Calibration(0., 1., {"priority": .75, "broad": .9}))


def test_forms_spent_and_empty_ban():
    board = Board((frozenset({"100"}), frozenset()))
    pick = Move(0, "pick", 1)
    assert "100" not in board.blocked(Move(0, "ban", 1))
    assert "100" in board.blocked(Move(1, "ban", 1))
    with pytest.raises(ValueError):
        board.push(pick, ("100",))
    with pytest.raises(ValueError):
        board.push(Move(0, "pick", 2), ("581", "585"))
    ban = Move(0, "ban", 1)
    board = board.push(ban, ()).push(ban, ("581",)).push(pick, ("585",))
    assert "582" in board.occupied
    assert board.picks == (("585",), ())
    assert board.rounds == 3
    with pytest.raises(ValueError):
        board.push(ban, ("583",))


def test_flexible_lanes_remain_open():
    trans, available = lanes()
    flex = trans[0, 1|2]
    assert available[flex] == 31
    taken = trans[flex, 2]
    assert available[taken] == 28 and trans[taken, 1] == -1


def test_hidden_future_does_not_change_proposal(simulator):
    board = Board((frozenset(), frozenset()))
    first = simulator.simulate(0., board, 88, 32)
    second = simulator.simulate(0., board, 88, 64)
    assert first.supported
    assert all(a[0] in simulator.policy.pool for a in first.actions)
    np.testing.assert_allclose(first.blue, second.blue[:, :first.blue.shape[1]])
    assert first.compare(0)["gain"] == pytest.approx(
        (first.blue[1+first.compare(0)["selected"], 16:] - first.blue[0, 16:]).mean())
    with pytest.raises(ValueError):
        simulator.simulate(.1, board, 47, options=[("unseen",)])
    with pytest.raises(ValueError):
        simulator.simulate(.1, board, 47, options=[first.actions[0], first.actions[0]])


def test_doubles_and_exact_last_pick(simulator, finals):
    game = next(g for g in finals.drafts if g.day == "2026-10-10")
    board = Board(tuple(s.spent for s in game.teams))
    policy = simulator.policy
    for move, turn in zip(policy.moves, game.turns, strict=True):
        dist = choices(policy, board)
        p = dist.probabilities
        assert p.sum() == pytest.approx(1.)
        for h in board.blocked(move):
            if h in policy.ids:
                j = policy.ids[h]
                assert not p[j].any()
                if p.ndim == 2:
                    assert not p[:, j].any()
        if move.slots == 2:
            assert np.allclose(p, np.triu(p, 1))
            top = dist.top(1)[0]
            a, b = (policy.pool[i] for i in top)
            first = simulator.simulate(0., board, 7, 16, options=[(a,b)])
            second = simulator.simulate(0., board, 7, 16, options=[(b,a)])
            np.testing.assert_array_equal(first.blue, second.blue)
            board.push(move, (a,b))
        if board.rounds == 16:
            end = simulator.simulate(.2, board, 7, 16)
            assert end.exact
            for j, action in enumerate(end.actions, 1):
                result = board.push(move, action)
                assert end.blue[j, 0] == pytest.approx(expit(simulator.prefix(.2, result)))
        board = board.push(move, turn.heroes)
    assert all(len(side) == 5 for side in board.picks)


def test_unobserved_format_not_learned_from_target(finals):
    with pytest.raises(ValueError, match="相同手序"):
        Policy(finals.drafts, date(2027, 1, 1), 8)
