"""未知选项保留质量，不按赛后实际英雄筛掉困难样本。"""

from contextlib import closing
from dataclasses import replace

import pytest

from kpl_core.dataset import connect

from eval.bp import preference
from eval.bp.masking import Board, masks
from eval.bp.preference import from_games
from eval.datasets.cohorts import cohorts


def test_unknown_category_and_nonempty_tail_remain_normalized():
    board = Board(None, 0, ("1", "2", "3", "4"), ("10", "11", "12", "13", "14"), ("5", "6"))
    counts = from_games([list("12345789") + ["10", "11"], list("126789") + ["10", "11", "12", "15"]])
    blocked = {*board.allies, *board.enemies, "7", "15"}
    fit = {"mass": 0.84, "other": 0.1, "other_given_absent": 0.2, "other_given_outside": 0.25}
    predicted = preference.predict(board, blocked, counts, fit)
    for name, p in predicted.items():
        assert sum(p.values()) == pytest.approx(1)
        assert not set(p) & blocked and min(p.values()) > 0
        if name in ("lanes", "partners"):
            assert p["5"] + p["6"] == pytest.approx(0.84)
    assert predicted["lanes"]["8"] == predicted["partners"]["8"]
    report = preference.score(predicted, "99", counts.seen)
    assert report["other"] == 1 and report["pair_gain"] == 0
    assert report["lanes_other"] == report["partners_other"] > 0
    p = predicted["lanes"]
    assert report["lanes_brier"] == pytest.approx(sum((v - int(k == preference.OTHER)) ** 2 for k, v in p.items()))
    with pytest.raises(ValueError, match="目标"):
        preference.score(predicted, "7", counts.seen)
    with pytest.raises(ValueError, match="不可用"):
        preference.predict(board, blocked | {"5"}, counts, fit)
    empty = preference.predict(replace(board, choices=()), blocked, counts, fit)
    assert empty["lanes"] == empty["partners"]
    assert empty["lanes"][preference.OTHER] == 0.2 and empty["popularity"][preference.OTHER] == 0.1
    assert predicted["partners"][preference.OTHER] == pytest.approx(0.04)
    depleted = preference.predict(replace(board, choices=()), set(counts.seen), counts, fit)
    assert depleted["partners"] == {preference.OTHER: 1}
    assert preference.allocate({}, 0.4) == {preference.OTHER: 1}
    with pytest.raises(ValueError, match="未见"):
        preference.allocate({"1": 1}, 0)


def test_fitting_omits_every_reference_series_and_never_reads_a_target(monkeypatch):
    with closing(connect()) as db:
        (batch,) = cohorts(db, "finals")
        source = preference.lane_reference
        reviewed = preference.reviewed
        seen, holdout = [], []

        def lanes(db, cohort, *, include):
            seen.append(include)
            return source(db, cohort, include=include)

        def held(db, games):
            holdout.append({g.match for g in games})
            return reviewed(db, games)

        monkeypatch.setattr(preference, "lane_reference", lanes)
        monkeypatch.setattr(preference, "reviewed", held)
        result = preference.fit_mass(db, batch)
    matches = {g.match for g in batch.reference}
    assert len(seen) == len(holdout) == len(matches) and set.union(*holdout) == matches
    for train, excluded in zip(seen, holdout, strict=True):
        assert len(excluded) == 1 and train == matches - excluded
    assert result["total"] + result["absent"] == 300
    assert result["other"] == (result["unknown_in_tail"] + result["unknown_absent"] + 0.5) / 301
    assert 0 < result["inside"] <= result["total"] and 0 < result["mass"] < 1


def test_every_game_contributes_exactly_ten_masks():
    with closing(connect()) as db:
        full = preference.evaluate(db, "finals")
    total = full["overall"]
    assert total["slots"] == 350 and 0 < total["other"] <= 350 - total["inside"]
    assert total["inside"] < total["pool"] < total["slots"]
    assert all(total[k]["n"] == 35 and total[k]["series"] == 8 for k in ("lane_gain", "pair_gain_brier"))
    assert all(g["slots"] == 10 for g in full["games"])


def test_distributions_are_normalized_and_fall_back_without_partners():
    with closing(connect()) as db:
        window = cohorts(db, "development")[0]
        observed = preference.reference(db, window)
        board = next(m.board for m in masks(db, window) if m.reason is None)
    for dist in preference.distributions(board, observed).values():
        assert sum(dist.values()) == pytest.approx(1) and min(dist.values()) > 0
    observed.together.clear()
    dist = preference.distributions(board, observed)
    assert dist["allies"] == pytest.approx(dist["popularity"])
