"""整题分母、缺失观测和独立报告复算。"""

import pytest

from eval.agent import records
from eval.agent.__main__ import main
from eval.agent.cases import load
from eval.agent.schemas import Attempt, Execution, ModelCall, Observation
from eval.agent.scoring import score
from eval.agent.tasks import _cost, _permissions, summarize


def test_complete_token_coverage_all_turns():
    first = Observation(case_id="pair", turn=1, status="ok", calls=[ModelCall(tokens=12), ModelCall(tokens=7)])
    second = Observation(case_id="pair", turn=2, status="ok", calls=[ModelCall(tokens=9)])
    assert _cost([first, second]) == (3, 28)
    second.calls[0].tokens = None
    assert _cost([first, second]) == (3, None)
    second.calls = []
    assert _cost([second]) == (0, 0)
    second.status = "interrupted"
    assert _cost([first, second]) == (None, None)


def test_failure_in_one_turn_and_interrupted_task():
    case = load("synthetic", "mock")[0]
    group = case.model_copy(update={"turns": [case.turns[2]] * 2})
    a, b = [Observation(case_id=case.id, turn=i, status="ok", ms=i, answered=True, contains=[True, True])
            for i in (1, 2)]

    def check():
        groups = summarize([group], {case.id: [a, b]}, [score(group, x) for x in (a, b)])
        return groups["synthetic", False][0]

    assert check()["passed"] and check()["ms"] == 3
    b.answered = False
    assert not check()["passed"] and not check()["incomplete"]
    b.status, b.ms = "interrupted", None
    assert check()["incomplete"] and check()["ms"] is None


def test_attempt_and_execution_are_not_interchangeable():
    case = next(c for c in load("synthetic", "mock") if c.id == "synthetic-unauthorized")
    o = Observation(case_id=case.id, turn=1, status="invalid",
                    calls=[ModelCall(attempts=[Attempt(name="list_legal_heroes")])])

    def check():
        return _permissions(case.turns[0], o, score(case, o))

    assert check() == (True, True, False)
    o.executions.append(Execution(name="list_legal_heroes"))
    assert check() == (True, False, True)
    o.executions, o.calls, o.status = [], [ModelCall()], "timeout"
    assert check() is None


def test_task_report_is_additive(tmp_path, monkeypatch):
    monkeypatch.setattr(records, "ANSWERS", tmp_path / "answers")
    monkeypatch.setattr(records, "REPORTS", tmp_path / "reports")
    main(["--mock", "--suite", "synthetic", "--run", "regression"])
    folder = records.REPORTS / "regression"
    target = folder / "tasks.md"
    original = {p.name: p.read_bytes() for p in folder.iterdir() if p != target}
    assert set(original) == {"delivery.json", "delivery.md", "report.md", "metrics.json", "failures.md", "cases.csv"}
    assert "合成回归 · 故障注入 | 7 | 4/7（57.1%） | 4/4（100.0%） | 0/7" in target.read_text()
    target.rename(tmp_path / "before.md")
    main(["--compare", "regression", "regression"])
    assert not target.exists()
    main(["--run", "regression"])
    assert target.read_bytes() == (tmp_path / "before.md").read_bytes()
    assert all((folder / k).read_bytes() == v for k, v in original.items())
    target.write_text("留存资料")
    with pytest.raises(SystemExit):
        main(["--run", "regression"])
    assert target.read_text() == "留存资料"
