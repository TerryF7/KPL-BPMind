"""批次在临时目录中执行，真实模式用合成传输，不读取模型连接。"""

import asyncio
import json

import httpx
import pytest

from bpmind.model import store
from bpmind.model.connection import ModelConnection
from eval.agent import records, runner
from eval.agent.__main__ import main, rescore
from eval.agent.cases import load
from eval.agent.mock import Simulator
from eval.agent.trace import ObservedConnection


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(records, "ANSWERS", tmp_path / "answers")
    monkeypatch.setattr(records, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(store, "current", lambda: pytest.fail("离线不能读取模型连接"))


def test_offline_cli_and_compare(capsys):
    main(["--suite", "synthetic"])
    assert not records.ANSWERS.exists()
    for name in ("base", "after"):
        main(["--mock", "--suite", "synthetic", "--run", name])
    main(["--run", "base", "--check"])
    main(["--compare", "base", "after"])
    assert "配对比较" in capsys.readouterr().out
    batch, rows = rescore("base")
    assert batch.turns == len(rows) and all(not r.failures for r in rows)
    assert len([r for r in rows if r.status != "ok"]) == 9
    assert "10/22" not in (records.directory("base") / "traces.jsonl").read_text()


def test_check_retains_report_and_rejects_unexpected_failure(monkeypatch):
    real = runner.run_case

    async def omit_answer(case, *args):
        rows = await real(case, *args)
        if case.id == "synthetic-direct":
            rows[0].answered = False
        return rows

    monkeypatch.setattr(runner, "run_case", omit_answer)
    with pytest.raises(SystemExit) as problem:
        main(["--mock", "--suite", "synthetic", "--run", "bad", "--check"])
    assert problem.value.code == 1
    assert "synthetic-direct" in (records.directory("bad", reports=True) / "failures.md").read_text()
    main(["--run", "bad"])


@pytest.mark.parametrize("args", [["--live"], ["--live", "--run", "a"], ["--live", "--max-calls", "1"],
                                  ["--live", "--run", "a", "--max-calls", "0"],
                                  ["--mock", "--live"], ["--run", "../escape"], ["--max-calls", "1"]])
def test_invalid_cli_rejected_before_model(args):
    with pytest.raises(SystemExit):
        main(args)
    assert not records.ANSWERS.exists()


def test_resume_limits_and_failed_observations(monkeypatch):
    tasks = [c for c in load("synthetic", "live") if c.id in {"synthetic-all", "synthetic-direct"}]
    source = ModelConnection("openai", "simulated-live", "not-saved", "https://example.invalid")
    sent = []

    def connect(source, capture):
        simulator = Simulator(capture.turn)

        def respond(request):
            sent.append(capture.turn.route)
            if capture.turn.route == "direct":
                return httpx.Response(429, json={"error": {"message": "private-detail"}})
            return simulator(request)

        return ObservedConnection(source, capture, httpx.MockTransport(respond))

    monkeypatch.setattr(runner, "ObservedConnection", connect)
    # 直答耗用 1 次，余下 2 次不足以覆盖带纠错的完整查询。
    batch = records.manifest("small", "synthetic", tasks, source, budget=3)
    _, partial, used = asyncio.run(runner.collect(batch, tasks, source))
    assert len(partial) == used == 1 and sent == ["direct"]
    with pytest.raises(ValueError, match="缺少"):
        records.read(batch, tasks)
    with pytest.raises(ValueError, match="新批次"):
        asyncio.run(runner.collect(batch.model_copy(update={"prompts": "changed"}), tasks, source))
    larger = batch.model_copy(update={"budget": 4})
    for _ in range(2):
        restored, rows, used = asyncio.run(runner.collect(larger, tasks, source))
        assert len(rows) == 2 and used == 3
        assert restored.budget == 4 and rows["synthetic-direct"][0].status == "provider"
        assert sent == ["direct", "agent", "agent"]
    for path in records.directory("small").iterdir():
        assert not any(s in path.read_text() for s in ("not-saved", "private-detail", "example.invalid"))


def test_crash_retains_failure_and_blocks_concurrent_read(monkeypatch):
    tasks = [load("synthetic", "mock")[0]]
    batch = records.manifest("interrupted", "synthetic", tasks)

    async def crash(*args):
        with pytest.raises(ValueError, match="正在采集"):
            rescore("interrupted")
        raise RuntimeError("unexpected")

    monkeypatch.setattr(runner, "run_case", crash)
    with pytest.raises(RuntimeError):
        asyncio.run(runner.collect(batch, tasks))
    _, rows, _ = asyncio.run(runner.collect(batch, tasks))
    assert all(row.status == "interrupted" for row in rows[tasks[0].id])
    assert len(rows[tasks[0].id]) == len(tasks[0].turns)


def test_invalid_traces_and_fingerprint():
    tasks = load("synthetic", "mock")[:1]
    batch = records.manifest("cache", "synthetic", tasks)
    asyncio.run(runner.collect(batch, tasks))
    with pytest.raises(ValueError, match="题库"):
        records.read(batch.model_copy(update={"plan": "other"}), tasks)
    path = records.directory("cache") / "traces.jsonl"
    lines = path.read_text().splitlines()
    path.write_text("\n".join(lines + lines))
    with pytest.raises(ValueError, match="重复"):
        records.read(batch, tasks)
    data = json.loads(lines[0])
    data["trace"]["turn"] = 3
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="摘要"):
        records.read(batch, tasks)
