"""离线汇总应独立于本机配置，按实际成功子集配对基线。"""

import asyncio
import json
from contextlib import closing
from types import SimpleNamespace

import pytest

from kpl_core.dataset import connect

from eval import __main__ as cli, collect
from eval.bp.report import render
from eval.recommendations import responses
from eval.recommendations.options import finishers, preferred
from eval.recommendations.pick import experiments


def test_only_successful_cases_contribute_to_the_conditional_baseline(tmp_path, monkeypatch):
    monkeypatch.setattr(responses.model_store, "current",
                        lambda: SimpleNamespace(connection=SimpleNamespace(model="fake")))

    async def answer(ctx, _):
        ids = sorted(finishers(ctx))
        # 让服务只在热度首选也可补位时返回名单，制造子集偏移。
        if ctx.model_dump_json() not in deliver:
            return responses.Reply(status="invalid", ids=[], ms=0)
        return responses.Reply(status="ok", ids=ids[:3], ms=0)

    with closing(connect()) as db:
        tasks, _ = experiments(db, "finals")
        deliver = {t.case.context.model_dump_json() for t in tasks
                   if preferred(t.case.frequency) in finishers(t.case.context)}
        monkeypatch.setattr(responses, "answer", answer)
        asyncio.run(responses.collect(tasks, responses.journal_path("fake", tmp_path), live=True))

        def offline():
            raise AssertionError("汇总不应读取模型凭证")

        monkeypatch.setattr(responses.model_store, "current", offline)
        page = render(db, "finals", {"pick": "fake"}, directory=tmp_path)
    lines = page.splitlines()
    row = next(s for s in lines if s.startswith("| 末选首选补齐"))
    assert "13/30 | 43.33% | 43.33% | 100.00% | 100.00%" in row
    assert "手次范围 700/700" in page and "精确手次 490/700" in page and "345/350" in page
    assert any("| 双选连续补齐 ↑ | 31/35 | — | — | 12.90% | — | —" in s for s in lines)

    assert "| 合计 | 35 | 285/350 | 2.208 | 2.048 | +0.161 " in page
    assert "| 合计 | 54 | 0.7498 | 0.7357 | +0.0141 " in page
    assert "| 蓝方末禁 | 28 | 0.0726 | 0.0332 | +0.0394 " in page
    assert "未提供禁用概率批次" in page


def test_offline_cli_reports_rules_without_model_or_saved_answers(monkeypatch, capsys, tmp_path):
    def unavailable(*args, **kwargs):
        pytest.fail("未指定批次时不应读取任何答卷或本地连接")

    monkeypatch.setattr(responses, "OUTPUT", tmp_path)
    monkeypatch.setattr(responses, "read_batch", unavailable)
    monkeypatch.setattr(responses.model_store, "current", unavailable)
    monkeypatch.setattr("sys.argv", ["eval", "--split", "finals"])
    cli.main()
    page = capsys.readouterr().out
    assert "| 末选首选补齐 ↑ | 30/35 | — | — | 43.33% | — | — |" in page
    assert "| 蓝方末禁 | 22/28 | — | — | — | — |" in page
    assert "目标 8 场 35 局" in page and "模拟前缀" in page
    assert not list(tmp_path.iterdir())


def test_preview_only_counts_initial_tasks(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(responses, "OUTPUT", tmp_path)
    monkeypatch.setattr(responses.model_store, "current", lambda: pytest.fail("预览不能读取模型"))
    monkeypatch.setattr("sys.argv", ["eval.collect", "pick", "--split", "finals"])
    collect.main()
    assert json.loads(capsys.readouterr().out) == {"task": "pick", "split": "finals", "planned": 78}
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(("entry", "argv"), [
    (cli, ["--live"]), (cli, ["--answers-dir", "."]), (cli, ["--ban-prob", "01"]),
    (collect, ["pick", "--live"]), (collect, ["pick", "--run", "trial"]),
    (collect, ["double", "--live", "--run", "trial", "--limit", "0"]),
])
def test_cli_rejects_ambiguous_or_unsafe_modes(entry, argv, monkeypatch):
    monkeypatch.setattr("sys.argv", ["eval", *argv])
    with pytest.raises(SystemExit) as exc:
        entry.main()
    assert exc.value.code == 2
