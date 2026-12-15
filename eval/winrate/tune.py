"""仅在 2019–2024 同届开发目标上比较战队记忆和衰减长度。"""

from datetime import timedelta

import numpy as np
from scipy.special import logit

from analytics.models.outcome import labels_for
from analytics.models.strength import Fixture, Prior, Strength

from .schedule import cutoff, eligible


def sensitivity(windows, games):
    specs = [Prior(h) for h in (60, 90, 135, 180, 365)] + [Prior(90, .1), Prior(135, .12), Prior(180, .16)]
    regular = eligible(g for g in games if g.timed and not g.blind)
    for days in (180, 365, 730):
        rows = []
        for w in windows:
            if w.protocol != "recent" or w.split != "development":
                continue
            first = cutoff(w)
            start = (first - timedelta(days=days)).isoformat()
            ref = [g for g in regular if start <= g.day and g.end[:10] < first.isoformat()]
            target = eligible(w.target)
            if not target or not ref:
                continue
            fixtures = list(map(Fixture.before, target))
            years = np.full(len(target), int(w.league[:4]))
            rates = [logit(Strength.fit(ref, first, prior).project(fixtures).probability) for prior in specs]
            rows.append(np.stack([labels_for(target), years, *rates]))
        y, years, *models = np.hstack(rows)
        for prior, z in zip(specs, models, strict=True):
            grid = np.arange(10, 31) / 20
            losses = np.array([np.logaddexp(0, z*k) - z*k*y for k in grid])
            i = np.argmin(losses[:, years < 2023].mean(1))
            yield dict(days=days, half_life=prior.half_life, player=prior.player, games=len(y),
                       temperature_multiplier=grid[i], selection_loss=losses[i, years >= 2023].mean(),
                       development_loss=losses[i].mean(), raw_loss=losses[10].mean())
