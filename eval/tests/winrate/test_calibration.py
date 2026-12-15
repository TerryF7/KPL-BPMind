import numpy as np
import pytest

from eval.winrate.metrics import auc, compared, ece
from eval.winrate.select import select
from eval.winrate.compare import indexed, pair


def test_cannot_select_on_holdout_or_short_calendar():
    for league, split in (("20260004", "finals"), ("20250001", "replication"), ("20260001", "development")):
        with pytest.raises(ValueError, match="禁止"):
            select([dict(league=league, split=split)])


def test_pair_requires_identical_targets_and_labels():
    sample = dict(split="finals", league="20260004", window="synthetic", day="2026-10-10",
                  game="example", match="one", outcome=1)
    rows = indexed([sample])
    assert list(pair(rows, rows)) == [(sample, sample)]
    with pytest.raises(ValueError, match="重复"):
        indexed([sample, sample])
    with pytest.raises(ValueError, match="未对齐"):
        list(pair(rows, {}))
    with pytest.raises(ValueError, match="标签"):
        list(pair(rows, indexed([dict(sample, outcome=0)])))


def test_replay_keeps_the_lineup_only_winner_as_a_diagnostic():
    from analytics.models.calibration import BASE

    # 合成数据只让熟练度携带信号，回放必须在能逐手计算的方案内重选。
    rows = []
    for year in (2022, 2023):
        for outcome in (0, 1):
            values = dict.fromkeys(["players", *BASE], .5)
            values["mastery"] = .9 if outcome else .1
            rows.append(dict(league=f"{year}0001", split="development", day=f"{year}-06-01",
                             outcome=outcome, **values))
    chosen, model, checks = select(rows, replay=True)
    assert chosen == "priority" and set(model.effects) == {"priority"}
    assert [r["candidate"] for r in checks if r["unrestricted"]] == ["comfort"]
    assert select(rows)[0] == "comfort"


def test_metrics_respect_series_duplicates_and_ties():
    y = np.array([0, 1, 0, 1])
    p = np.array([.2, .6, .6, .8])
    assert auc(y, p) == pytest.approx(.875)
    assert auc(np.ones(4), p) is None
    assert ece(y, np.full(4, .5)) == 0.
    rows = [dict(game=str(i), match=str(i//2), league="2026", outcome=a, post=b, pre=.5)
            for i, (a,b) in enumerate(zip(y, p))]
    result, = compared(rows, [("post", "pre")], draws=100)
    assert (result["series"], result["games"]) == (2, 4)
    assert result["delta"] < 0
    with pytest.raises(ValueError, match="重复"):
        list(compared(rows + rows[:1], [("post", "pre")], draws=100))
