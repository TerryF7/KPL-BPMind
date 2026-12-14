"""更新公式、不可观察字段、弱证据回缩与赛季身份。"""

from dataclasses import replace
from datetime import date

import numpy as np
import pytest
from scipy.special import expit

from analytics.models.ratings import Rating, glicko
from analytics.models.strength import (
    FIVE, HIERARCHY, PLAYERS, TEAM, Fixture, Prior, Projection, Strength, design, weights,
)

CUTOFF = date(2026, 10, 10)


def test_glickman_example_and_inactive_periods():
    scale = 173.7178
    initial = Rating(0, 200 / scale)
    games = [(Rating((r - 1500) / scale, rd / scale), y)
             for r, rd, y in [(1400, 30, 1), (1550, 100, 0), (1700, 300, 0)]]
    new = initial.update(games)
    assert new.mu * scale + 1500 == pytest.approx(1464.05, abs=.01)
    assert new.phi * scale == pytest.approx(151.52, abs=.01)
    assert new.sigma == pytest.approx(.059996, abs=1e-6)
    assert new.update([]) == new.idle(1)
    assert new.idle(15).phi > new.phi
    assert new.idle(15).mu == new.mu


def test_day_frozen_and_pregame_information(finals):
    past = [g for g in finals.drafts if g.day < CUTOFF.isoformat()]
    g = next(g for g in finals.drafts if g.day == CUTOFF.isoformat())
    fixture = Fixture.before(g)
    assert abs(fixture.tier_gap) == 1
    assert replace(fixture, groups=("S", "B")).tier_gap == 2
    assert replace(fixture, groups=("S", "大师")).tier_gap == 0
    def hide(s):
        return replace(s, lineup=tuple(replace(p, hero="", lane="") for p in reversed(s.lineup)))
    assert Fixture.before(replace(g, teams=tuple(map(hide, g.teams)), winner=1-g.winner, turns=())) == fixture
    with pytest.raises(ValueError):
        Strength.fit([*past, g], CUTOFF)
    with pytest.raises(ValueError):
        Strength.fit([*past, past[0]], CUTOFF)
    assert list(glicko(past, [fixture], CUTOFF)) == pytest.approx(
        list(glicko(past[::-1], [fixture], CUTOFF)))
    assert weights(past, CUTOFF, 14)[0] < weights(past, CUTOFF, 14)[-1]


def test_hierarchy_preserves_marginal_scale_and_cold_starts(finals):
    fixture = Fixture.before(finals.drafts[0])
    for prior in (TEAM, FIVE, PLAYERS, HIERARCHY):
        x, _, _ = design([prior.terms(fixture)])
        assert x.power(2).sum() == pytest.approx(.22**2 + 2*.5**2)
    changed = replace(fixture, rosters=(("新选手", *fixture.rosters[0][1:]), fixture.rosters[1]))
    _, index, _ = design([HIERARCHY.terms(fixture)])
    _, _, extra = design([HIERARCHY.terms(changed), HIERARCHY.terms(replace(fixture, season="2027"))], index)
    assert extra == pytest.approx([.12**2 + .15**2, 10*.12**2 + 2*.15**2])
    projection = Projection(np.array([1., -1., 0.]), np.ones(3))
    p = projection.probability
    assert .5 < p[0] < expit(1.)
    assert p[0] + p[1] == pytest.approx(1.)
    assert p[2] == pytest.approx(.5)
    lo, hi = projection.interval()
    assert np.all((lo < p) & (p < hi))


def test_posterior_has_no_non_league_identity(tournaments):
    sample = next(g for e in tournaments.values() for g in e.drafts
                  if g.timed and sum(s.known for s in g.teams) == 1)
    fixture = Fixture.before(sample)
    assert fixture.rosters[fixture.teams.index(None)] == ()
    model = Strength.fit([sample], date(2027, 1, 1), Prior(180, .14))
    assert len([k for k in model.index if k[0] == "player"]) == 5
    assert model.project([fixture]).sd[0] > 0
