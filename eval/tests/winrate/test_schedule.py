from dataclasses import replace

import numpy as np
import pytest

from analytics.players.history import historical_drafts

from eval.datasets.windows import Window
from eval.validation.scoring import _outcomes
from eval.winrate.schedule import cutoff, eligible, schedule
from eval.winrate.scoring import pregame, score


@pytest.fixture(scope="module")
def windows():
    return {w.key: w for w in schedule()}


def test_references_and_equal_targets(windows):
    assert len(windows) == 551
    early = [w for w in windows.values() if w.protocol == "history" and w.league.startswith("2019")]
    assert len(early) == 32 and sum(len(eligible(w.target)) for w in early) == 952
    spring = min((w for w in windows.values() if w.protocol == "history" and w.league == "20200001"),
                 key=cutoff)
    assert any(g.league.startswith("2019") for g in spring.reference)
    for w in windows.values():
        if w.protocol != "history":
            continue
        recent = windows[w.key.replace("history/", "recent/")]
        assert recent.target == w.target
        assert set(g.id for g in recent.reference) <= set(g.id for g in w.reference)
        assert max(g.end[:10] for g in w.reference) < min(g.day for g in w.target)
    finals, = [w for w in windows.values() if w.protocol == "frozen" and w.split == "finals"]
    assert (len(finals.reference), len(finals.target)) == (30, 35)


def test_reproduce_prior_baselines(windows):
    w = next(w for w in windows.values() if w.protocol == "frozen")
    previous = {(r.game, r.model): r.probability for r in
                _outcomes(w, *historical_drafts(w.reference, w.target))}
    for r in score(w):
        assert r["bt"] == pytest.approx(previous[r["game"], "team"])
        assert r["elo"] == pytest.approx(previous[r["game"], "elo"])


def test_leakage_boundary(windows):
    w = next(w for w in windows.values() if w.protocol == "history")
    ref = eligible(w.reference)
    g = eligible(w.target)[0]
    p, _ = pregame(ref, [g], cutoff(w))
    squads = tuple(replace(s, lineup=tuple(replace(a, hero="?", lane="?") for a in s.lineup)) for s in g.teams)
    changed = replace(g, teams=squads, turns=(), winner=1-g.winner)
    q, _ = pregame(ref, [changed], cutoff(w))
    for name in p:
        np.testing.assert_allclose(p[name], q[name])
    with pytest.raises(ValueError):
        Window(w.protocol, w.split, (*ref, g), (g,))
