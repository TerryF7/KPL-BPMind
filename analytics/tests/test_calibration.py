import numpy as np
import pytest
from scipy.special import expit

from analytics.models.calibration import BASE, Calibration, logits
from analytics.models.draft_signal import Book, Effect


def test_calibrated_increment_and_collapsed_coordinates():
    rng = np.random.default_rng(4)
    cards = np.arange(1, 11).reshape(1, 2, 5)
    experience = np.array([.7])
    book = Book({str(i): i for i in range(1, 11)}, {}, {})
    scores = {"players": expit(.25)}
    for key in BASE:
        book.effects[key] = Effect(rng.normal(size=11)*.1, .01, rng.normal(size=(11, 11))*.01,
                                   rng.normal(size=(11, 11))*.01)
        scores[key] = expit(.25 + book.effects[key].values(cards, experience))
    model = Calibration(.05, 1.1, {k: rng.random() for k in BASE})
    combined = model.combine(book)
    assert model.post(scores) == pytest.approx(model.pre(scores["players"]) + combined.values(cards, experience))


def test_calibration_keeps_same_origin_and_clips_invalid_inputs():
    p = np.linspace(.05, .95, 50)
    y = (p > .52).astype(float)
    prob = {"players": p, "hero": p, "priority": 1-p}
    fit = Calibration.fit(prob, y, ("hero", "priority"))
    assert fit.effects["priority"] == pytest.approx(0)
    np.testing.assert_allclose(fit.pre(p), fit.post(prob))
    assert np.isfinite(logits([0, 1])).all()
    with pytest.raises(ValueError):
        logits([np.nan])
    with pytest.raises(ValueError):
        Calibration.fit(prob, np.ones(len(y)), ("hero",))
