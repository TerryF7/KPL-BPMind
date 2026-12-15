"""逐局差值按系列赛整块配对重抽。"""

import numpy as np


def paired_bands(matches, differences, draws=2000):
    ids, units = np.unique(matches, return_inverse=True)
    if len(ids) < 2 or draws < 1:
        return [(None, None)] * differences.shape[1]
    sizes = np.bincount(units)
    totals = np.zeros((len(ids), differences.shape[1]))
    np.add.at(totals, units, differences)
    rng = np.random.default_rng(20261214)
    values = []
    for start in range(0, draws, 128):
        n = min(draws - start, 128)
        indices = rng.integers(0, len(ids), size=(n, len(ids)))
        weights = np.zeros((n, len(ids)))
        np.add.at(weights, (np.arange(n)[:, None], indices), 1)
        values.append((weights @ totals) / (weights @ sizes)[:, None])
    return np.quantile(np.vstack(values), [.025, .975], axis=0).T.tolist()
