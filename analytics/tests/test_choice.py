from dataclasses import replace

import numpy as np
import pytest

from analytics.decisions import replay
from analytics.models.choice import OTHER, PASS, Choice
from analytics.models.roles import Roles


def test_position_never_exposes_next_decision(finals):
    model = Choice(finals.drafts[:30])
    g = finals.drafts[30]
    state, labels = list(replay(g))[6]
    assert len(labels) == 2
    assert not set(labels).intersection(state.own)
    assert model.labels(state, ("not-seen", "also-new")) == [model.index[OTHER]] * 2
    before = model.predict(state)
    assert "not-seen" not in model.index
    for p in before.values():
        assert p.sum() == pytest.approx(1)
        assert p[model.index[OTHER]] > 0 and p[model.index[PASS]] == 0
        assert all(not p[model.index[h]] for h in state.blocked if h in model.index)
    with pytest.raises(ValueError):
        model.labels(state, (next(iter(state.blocked)),))
    changed = replace(g, turns=(*g.turns[:6], replace(g.turns[6], heroes=("1", "2")), *g.turns[7:]))
    after = model.predict(list(replay(changed))[6][0])
    assert all(np.array_equal(before[k], after[k]) for k in before)


def test_empty_and_ineffective_ban(tournaments):
    summer = tournaments["20260003"]
    model = Choice(summer.drafts[:20])
    g = next(g for g in summer.games if g.match == "2026072502" and g.number == 2)
    pos, labels = next(replay(g))
    assert model.labels(pos, ()) == model.labels(pos, labels) == [model.index[PASS]]
    assert all(p[model.index[PASS]] > 0 for p in model.predict(pos).values())


def test_role_fit_uses_previous_matches_only(finals):
    ids = {h: i for i, h in enumerate(finals.heroes)}
    roles = Roles(finals.drafts, ids)
    assert np.allclose(roles.open_lanes(()), np.ones(len(ids)))
    assert np.allclose(roles.open_lanes(("unknown",)), np.ones(len(ids)))
    assert np.allclose(roles.open_lanes(("509", "155")), roles.open_lanes(("155", "509")))
    assert roles.open_lanes(("509",))[ids["525"]] < roles.open_lanes(("509",))[ids["155"]]
