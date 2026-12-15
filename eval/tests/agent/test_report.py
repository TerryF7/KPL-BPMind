"""只用合成评分验证报表，不依赖模型、数据库或已保存的批次。"""

import json

import pytest

from eval.agent.compare import compare
from eval.agent.report import write
from eval.agent.schemas import Manifest, Score
from eval.agent.scoring import LABELS
from eval.shared.files import csv_rows


def batch(run="before", **changes):
    args = dict(mode="mock", model="simulated", code="a", prompts="b", dataset="test", plan="c",
                created="2026-12-15", tasks=1, turns=2)
    return Manifest(run=run, **(args | changes))


def score(turn, success, tokens=None, suite="synthetic"):
    return Score(case_id="demo", suite=suite, turn=turn, question="问|题", status="ok",
                 metrics=dict(success=success, calls=1, tokens=tokens, ms=10),
                 failures=[] if success else ["缺少证据"])


def test_publish_and_verify(tmp_path):
    folder = tmp_path / "run"
    rows = [score(1, True), score(2, False, 160), score(1, True, suite="review")]
    manifest = batch(tasks=2, turns=3)
    write(folder, manifest, rows)
    write(folder, manifest, rows)
    assert {f.name for f in folder.iterdir()} == {"report.md", "metrics.json", "cases.csv", "failures.md"}
    report = (folder / "report.md").read_text()
    assert "离线模拟" in report and "战术优劣未评分" in report
    failures = (folder / "failures.md").read_text()
    assert r"demo | 2 | 问\|题 | ok | 缺少证据" in failures
    metrics = json.loads((folder / "metrics.json").read_text())
    assert metrics["synthetic"]["success"] == {"n": 2, "value": 0.5}
    assert metrics["synthetic"]["tokens"]["n"] == 1
    assert metrics["review"]["success"]["value"] == 1
    assert [r["turn"] for r in csv_rows(folder / "cases.csv")] == ["1", "2", "1"]
    (folder / "metrics.json").write_text("原文件")
    with pytest.raises(ValueError, match="保留"):
        write(folder, manifest, rows)
    assert (folder / "metrics.json").read_text() == "原文件"


def test_compare_pairs_by_keys_and_uses_shared_denominator():
    before = [score(1, True, 500), score(2, False, 25)]
    after = [score(2, True, 23), score(1, False)]
    report = compare(batch(), before, batch("after", code="new"), after)
    assert f"| {LABELS['success']} | 2 | 50.00% | 50.00% | demo 第 2 轮 | demo 第 1 轮 |" in report
    assert f"| {LABELS['tokens']} | 1 | 25.00 | 23.00 |" in report


@pytest.mark.parametrize("change", [{"plan": "x"}, {"dataset": "y"}, {"mode": "live"}])
def test_reject_different_plan(change):
    rows = [score(1, True), score(2, True)]
    with pytest.raises(ValueError, match="相同"):
        compare(batch(), rows, batch("after", **change), rows)


def test_reject_duplicate_or_missing_turn():
    rows = [score(1, True), score(2, True)]
    for other in [rows[:1], rows + rows]:
        with pytest.raises(ValueError):
            compare(batch(), rows, batch("after"), other)
