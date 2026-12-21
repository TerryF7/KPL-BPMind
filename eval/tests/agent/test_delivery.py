"""整题交付与多次复测。只用合成轨迹和离线答卷。"""

import json

import pytest

from eval.agent import delivery, records, stability, tasks
from eval.agent.__main__ import main
from eval.agent.pairs import batch
from eval.agent.pairs.__main__ import main as review
from eval.agent.stability import Outcome
from eval.tests.agent.test_pair_harness import questions


def test_deadline_includes_boundary_but_not_fast_failures_or_missing_times():
    row = delivery.summary([(True, 5000), (True, 5001), (False, 1), (False, None), (True, None)])
    assert row == dict(n=5, passed=3, on_time=1, timed=3, on_time_rate=0.2,
                       p50_ms=5000, p90_ms=5001, p95_ms=5001, max_ms=5001)
    assert delivery.summary([])["on_time_rate"] is None
    assert delivery.summary([(False, None)])["max_ms"] is None


def test_percentiles_take_nearest_rank_and_keep_slow_failures():
    row = delivery.summary((ms < 70, ms) for ms in range(80, 0, -1))
    assert [row[key] for key in ("p50_ms", "p90_ms", "p95_ms", "max_ms")] == [40, 72, 76, 80]


def test_expected_model_route_counts_interruption_and_excludes_fault_injection():
    groups = tasks.delivery_groups({
        ("synthetic", False): [dict(model_task=True, passed=False, ms=None),
                               dict(model_task=False, passed=True, ms=0)],
        ("synthetic", True): [dict(model_task=True, passed=True, ms=1)],
    })
    assert groups["模型任务"] == delivery.summary([(False, None)])
    assert groups["本地任务"] == delivery.summary([(True, 0)])


def test_stability_separates_pass_variation_from_choices():
    yes = Outcome(True, 5000, (("lineup", "A"), ("opponent", "B")))
    no = Outcome(False, 2)
    first = dict(stable=yes, changed=yes, failed=no, sometimes=no)
    second = dict(stable=yes, changed=Outcome(True, 5001, (("lineup", "B"), ("opponent", "A"))),
                  failed=no, sometimes=yes)
    assert stability.summarize([first, second], pairs=True) == dict(
        n=4, passed_every=2, timely_every=1, passed_never=1, variable=["sometimes"], same_choices=1)
    with pytest.raises(ValueError, match="题号"):
        stability.summarize([first, dict(second, extra=yes)])


def test_read_independent_runs_and_reject_config_drift(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(records, "ANSWERS", tmp_path / "answers")
    monkeypatch.setattr(records, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(batch, "sample", questions)
    for name in ("first", "second"):
        main(["--mock", "--suite", "synthetic", "--run", name])
        review(["--mock", "--size", "3", "--run", name + "-review"])
    capsys.readouterr()
    stability.main(["first", "second"])
    groups = json.loads(capsys.readouterr().out)["groups"]
    assert groups["模型任务"]["passed_every"] == 5
    assert groups["本地任务"]["passed_every"] == groups["本地任务"]["n"]
    stability.main(["--pairs", "first-review", "second-review"])
    groups = json.loads(capsys.readouterr().out)["groups"]
    assert set(groups) == {"single", "dual", "adaptive"}
    assert all(g["same_choices"] == 3 for g in groups.values())
    with pytest.raises(ValueError, match="不同"):
        stability.compare(["first", "first"])
    path = records.directory("second") / "manifest.json"
    data = json.loads(path.read_text())
    path.write_text(json.dumps(dict(data, code="0" * 64)))
    with pytest.raises(ValueError, match="源码"):
        stability.compare(["first", "second"])
