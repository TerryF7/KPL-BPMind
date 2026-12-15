from collections import Counter
from contextlib import closing
from dataclasses import replace

import pytest

from kpl_core.dataset import connect

from eval.datasets.windows import calendar, evaluation_events
from eval.shared.bootstrap import paired_bands
from eval.validation.metrics import compare
from eval.validation.scoring import evaluate


@pytest.fixture(scope="module")
def windows():
    with closing(connect()) as db:
        return calendar(db, evaluation_events(db))


def test_2019_overlapping_events_are_never_used_as_complete_history(windows):
    assert not any(w.league == "20190002" and w.protocol == "transfer" for w in windows)
    assert any(w.league == "20190002" and w.protocol == "recent" for w in windows)
    spring, = [w for w in windows if w.protocol == "transfer" and w.league == "20200001"]
    assert {g.league for g in spring.reference} == {"20190006"}


def test_rolling_transfer_and_fixed(windows):
    assert Counter(w.protocol for w in windows) == dict(transfer=31, recent=252, frozen=16)
    targets = set()
    short = Counter()
    for w in windows:
        m = w.manifest()
        assert m["gap_days"] >= 1
        assert m["reference_end"][:10] < m["target_start"]
        assert not set(m["reference_ids"]) & set(m["target_ids"])
        for gid in m["target_ids"]:
            assert (w.protocol, gid) not in targets
            targets.add((w.protocol, gid))
        if w.protocol == "frozen":
            short[w.split] += len(w.target)
        if w.protocol == "transfer" and w.split == "finals":
            assert {g.league for g in w.reference} == {"20260003"}
            assert len(w.reference) == 557 and len(w.target) == 238
    assert short == {"development": 129, "replication": 95, "finals": 35}


def test_overlap_guard(windows):
    w = windows[-1]
    with pytest.raises(ValueError):
        replace(w, target=w.reference)
    with pytest.raises(ValueError):
        replace(w, reference=(replace(w.reference[0], match=w.target[0].match),))
    with pytest.raises(ValueError):
        replace(w, reference=(replace(w.reference[0], end=w.reference[0].start),))


def test_fixed_test_targets_cannot_change_own_prediction(windows):
    w = next(w for w in windows if w.protocol == "frozen" and w.split == "finals")
    rows, coverage = evaluate(w)
    assert coverage["pick_slots"] == coverage["ban_slots"] == 350
    assert coverage["player_sides"] == 70
    flipped = tuple(replace(g, winner=1-g.winner) for g in w.target)
    other, _ = evaluate(replace(w, target=flipped))
    for a, b in zip(rows, other, strict=True):
        assert (a.game, a.model, a.probability) == (b.game, b.model, b.probability)
        if a.task == "outcome":
            assert a.outcome != b.outcome
        else:
            assert a == b
    first, _ = evaluate(replace(w, target=w.target[:1]))
    assert first == [r for r in rows if r.game == w.target[0].id]
    paired = compare(rows, 100)
    assert {r["series"] for r in paired} == {8}
    assert {r["games"] for r in paired} == {35}


def test_transition_and_non_kpl(windows):
    w = next(w for w in windows if w.protocol == "transfer" and w.league == "20240003")
    rows, counts = evaluate(w)
    assert counts["different_format"] == 17 * 236
    assert {r.task for r in rows} == {"outcome", "assignment"}
    mixed = next(w for w in windows if w.protocol == "transfer" and w.league == "20230003")
    scores, _ = evaluate(mixed)
    assert {r.field for r in scores if r.task == "outcome"} == {"kpl", "mixed"}
    assert {r.field for r in scores if r.task == "assignment"} == {"kpl", "mixed"}
    assert {r.field for r in scores if r.task == "pick"} == {"kpl", "mixed", "other"}


def test_cluster_resampling():
    import numpy as np

    deltas = np.asarray([[1., -1.], [1., -1.], [1., -1.], [-1., 1.]])
    assert paired_bands(["a"]*4, deltas) == [(None, None), (None, None)]
    assert np.allclose(paired_bands(["a", "a", "a", "b"], deltas), [[-1, 1], [-1, 1]])
