"""枚举小集合核对归一化、未知英雄罚分和赛前状态。"""

import math
from contextlib import closing
from itertools import combinations

import pytest

from kpl_core.dataset import connect

from eval.bp import ban_set as study
from eval.bp.structure import states
from eval.datasets.cohorts import cohorts


def test_fixed_size_law_matches_exhaustive_enumeration_and_is_order_independent():
    weights = {str(h): h / (11 - h) for h in range(1, 9)}
    for k in (1, 3, 5, 8):
        law = study.distribution(weights, k)
        all_sets = {s: math.prod(weights[h] for h in s) for s in combinations(weights, k)}
        assert law.normalizer == pytest.approx(sum(all_sets.values()))
        for h in weights:
            p = sum(v for s, v in all_sets.items() if h in s) / sum(all_sets.values())
            assert law.inclusion[h] == pytest.approx(p)
        assert sum(law.inclusion.values()) == pytest.approx(k)
    seen = list(weights)[:5]
    law = study.distribution(weights)
    assert study.loss(law, seen) == study.loss(law, seen[::-1])
    assert study.loss(law, seen)[1] == pytest.approx(-math.log(math.prod(weights[h] for h in seen)/law.normalizer))
    for wrong in ({}, {"a": 1}, {**weights, "a": 0}, {**weights, "b": math.inf}):
        with pytest.raises(ValueError):
            study.distribution(wrong)


def test_unknown_heroes_are_never_omitted_from_brier():
    law = study.distribution(dict.fromkeys("abcde", 1))
    assert study.loss(law, "abcde") == (0, 0)
    assert study.loss(law, "abcdX") == (0.4, None)
    assert study.loss(law, "vwxyz") == (2, None)
    with pytest.raises(ValueError):
        study.loss(law, "abcda")


def test_estimator_and_probability_mass_agree_with_small_exact_examples():
    weights = {str(h): h for h in range(1, 9)}
    spent = {"1", "2", "3"}
    masses = study.mass(weights, spent, 5)
    for beta in (-1, 0, 0.5):
        law = study.predict(weights, set(), spent, beta)["depletion"]
        assert study.expected(masses, beta) == pytest.approx(sum(law.inclusion[h] for h in spent))
    assert study.estimate([]) == 0
    assert study.estimate([([1, 2, 1], 1)]) == 0
    assert study.estimate([([1, 2, 1], 0)]) < 0 < study.estimate([([1, 2, 1], 2)])
    assert study.expected([0, 1, 0], 2000) == 1


def test_pressure_is_based_on_the_correct_team_and_does_not_see_the_target_game(monkeypatch):
    with closing(connect()) as db:
        b = cohorts(db, "development")[0]
        base, beta = study.fit(db, b)
        game, played, used = list(states(db, b))[1]
        altered = type(played)(played.picks, played.bans[::-1])
        for board in (played, altered):
            monkeypatch.setattr(study, "states", lambda *_: [(game, board, used)])
            items = list(study.examples(db, b, base, beta))
            for g, side, pred, actual in items:
                assert g.number == 2 and actual == board.bans[side]
                assert not set(pred["frequency"].weights) & used[1-side]
                for h, w in pred["frequency"].weights.items():
                    assert pred["depletion"].weights[h] == w * (math.exp(beta) if h in used[side] else 1)
            if board is played:
                original = items
            else:
                assert [t[2] for t in original] == [t[2] for t in items]


def test_observations_and_complete_support_are_counted_separately():
    with closing(connect()) as db:
        scores = study.evaluate(db, "development")
    x = scores["overall"]
    assert x["games"] == 97 and x["sides"] == 194
    assert x["brier"]["gain"]["series"] == 32 and x["brier"]["gain_windows"]["windows"] == 7
    assert x["brier"]["gain"]["n"] == 194
    assert x["log_loss"]["gain"]["n"] == sum(r["missed"] == 0 for r in scores["sides"]) == 181


def test_fit_uses_no_target_and_holds_out_whole_reference_series(monkeypatch):
    calls = []
    original = study.reference

    def log(rows):
        calls.append({g.id for g, _, _ in rows})
        return original(rows)

    monkeypatch.setattr(study, "reference", log)
    with closing(connect()) as db:
        batch, = cohorts(db, "finals")
        _, beta = study.fit(db, batch)
    ids = {g.id for g in batch.reference}
    assert math.isfinite(beta) and calls[-1] == ids
    assert calls[:-1] == [{g.id for g in batch.reference if g.match != mid}
                          for mid in sorted({g.match for g in batch.reference})]
    assert not any(g.id in group for group in calls for g in batch.target)
