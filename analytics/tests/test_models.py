from dataclasses import replace

import numpy as np
import pytest

from analytics.models.outcome import JOINT, Draft, design, fit, freeze, labels_for, resample, roster_mix
from analytics.players.assignment import Assignment
from analytics.players.history import historical_drafts


def test_sign_and_estimation(finals):
    x = [freeze(g) for g in finals.drafts]
    mix = roster_mix(x)
    one = x[0]
    reversed_draft = Draft(one.red, one.blue)
    matrix, index = design([one, reversed_draft], mix, JOINT)
    totals = np.asarray(matrix.sum(0)).ravel()
    assert totals[index["side",]] == 1
    assert np.count_nonzero(totals) == 1
    model = fit(x, labels_for(finals.drafts), JOINT)
    p = model.predict(x)
    assert np.all((p > 0) & (p < 1))
    assert len(model.index) == len(fit(x, labels_for(finals.drafts), JOINT).index)
    with pytest.raises(ValueError):
        fit(x, labels_for(finals.drafts), weights=[0]*len(x))


def test_resample_matches_coefficients_by_key(finals):
    games = finals.drafts
    drafts = [freeze(g, retrospective=True) for g in games]
    labels = labels_for(games)
    model = fit(drafts, labels)
    matches = [g.match for g in games]
    keys = [key for key in model.index if key[0] == "team"]
    full = resample(model, drafts, labels, matches, keys, draws=3, seed=42)
    subset = [keys[-1], ("team", "unknown"), keys[0]]
    selected = resample(model, drafts, labels, matches, subset, draws=3, seed=42)
    assert list(selected) == [keys[-1], keys[0]]
    for key in selected:
        np.testing.assert_array_equal(selected[key], full[key])


def test_no_target_allocation_or_outcome_leak(finals):
    train = tuple(g for g in finals.drafts if g.day < "2026-10-10")
    test = tuple(g for g in finals.drafts if g.day == "2026-10-10")

    def change(game):
        teams = []
        for team in game.teams:
            names = team.roster[1:] + team.roster[:1]
            lineup = tuple(replace(p, name=name, lane="未知") for p, name in zip(team.lineup, names))
            teams.append(replace(team, lineup=lineup))
        return replace(game, winner=1-game.winner, teams=tuple(teams))

    x, y = historical_drafts(train, test)
    assert all(d.experience == 0 for d, g in zip(x, train) if g.day == train[0].day)
    assert (x, y) == historical_drafts(train, tuple(map(change, test)))
    assert historical_drafts(train, test[:1])[1] == y[:1]
    with pytest.raises(ValueError):
        historical_drafts(test, train)
    with pytest.raises(ValueError):
        historical_drafts(train[:1], train[1:2])


def test_joint_assignment_is_a_distribution(finals):
    assignment = Assignment(finals.drafts[:25])
    g = finals.drafts[50]
    club = freeze(g).blue
    label = assignment.label(club, {x.name: x.hero for x in g.teams[0].lineup})
    for distribution in assignment.predict(club).values():
        assert len(distribution) == 120
        assert 0 < distribution[label] < 1
        assert distribution.sum() == pytest.approx(1)
    with pytest.raises(ValueError):
        assignment.predict(replace(club, team=None))
