from dataclasses import replace
from datetime import date

import numpy as np
import pytest

from analytics.models.draft_signal import Book, Effect, encode, history
from analytics.models.interaction import Basis, Pairs, embedding, incidence
from analytics.models.strength import Fixture


def test_low_rank_and_sparse_matrices_decode_exactly():
    rng = np.random.default_rng(428)
    cards = np.array([rng.choice(np.arange(1, 22), (2, 5), replace=False) for _ in range(50)])
    teams = incidence(cards, 22)
    for model, data in ((Basis(embedding(teams, np.ones(len(cards)))), teams), (Pairs(22), cards)):
        x = model.design(data)
        theta = rng.normal(size=x.shape[1])
        ally, enemy = model.decode(theta)
        np.testing.assert_allclose(ally, ally.T, atol=1e-12)
        np.testing.assert_allclose(enemy, -enemy.T, atol=1e-12)
        effect = Effect(np.zeros(22), 0., ally, enemy)
        np.testing.assert_allclose(effect.values(cards, 0.), x @ theta, atol=1e-12)
        np.testing.assert_allclose(effect.values(cards[:, ::-1], 0.), -x @ theta, atol=1e-12)
        assert not ally[0].any() and not enemy[0].any()


def test_earlier_days_and_hidden_pairing(finals):
    cutoff = date(2026, 10, 10)
    games = [g for g in finals.drafts if g.day < cutoff.isoformat()]
    exp, _ = history(games)
    assert all(e == 0 for g, e in zip(games, exp) if g.day == games[0].day)
    book = Book.fit(games, cutoff, finals.id)
    g = next(g for g in finals.drafts if g.day == cutoff.isoformat())
    before = Fixture.before(g)
    picks = tuple(s.picks for s in g.teams)
    swapped = replace(before, teams=before.teams[::-1], rosters=before.rosters[::-1])
    unknown = (tuple(f"new{i}" for i in range(5)), tuple(f"other{i}" for i in range(5)))
    deltas = book.evaluate([before, before, swapped, before],
                           [picks, tuple(p[::-1] for p in picks), picks[::-1], unknown])
    for values in deltas.values():
        assert np.isfinite(values).all()
        assert values[0] == pytest.approx(values[1])
        assert values[0] == pytest.approx(-values[2])
        assert values[3] == pytest.approx(0)
    assert set(book.index) == {h for g in games for t in g.turns for h in t.heroes}
    changed = replace(g, winner=1-g.winner, teams=tuple(
        replace(s, lineup=tuple(replace(a, name=n, lane="?") for a, n in
                    zip(s.lineup, s.roster[1:] + s.roster[:1], strict=True))) for s in g.teams))
    assert Fixture.before(changed) == before
    assert tuple(s.picks for s in changed.teams) == picks
    assert encode(book.index, unknown) == [[0]*5, [0]*5]
    with pytest.raises(ValueError):
        encode(book.index, (picks[0], picks[0]))
    with pytest.raises(ValueError):
        Book.fit([*games, g], cutoff, finals.id)
    missing = Book.fit(games, cutoff, finals.id, version="未观察版本")
    assert all(not missing.effects[name].single.any() for name in ("hero", "mastery", "latent", "pairs"))
