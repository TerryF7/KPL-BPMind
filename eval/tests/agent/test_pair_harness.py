"""真实接口的测试也使用内存传输，不读用户配置。"""

import asyncio
import json

import httpx
import pytest

from bpmind.draft.pair_review import prepare_review
from bpmind.model import store
from bpmind.model.connection import ModelConnection
from bpmind.schemas import PairFact
from eval.agent import records
from eval.agent.pairs import alignment, batch, report, runner
from eval.agent.pairs.__main__ import main
from eval.agent.trace import ObservedConnection
from eval.tests.agent.test_pair_review import sample


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(records, "ANSWERS", tmp_path / "answers")
    monkeypatch.setattr(records, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(store, "current", lambda: pytest.fail("不得读取真实配置"))
    monkeypatch.setattr(batch, "sample", questions)


def questions(size=3, offset=0, *, league="20260004"):
    assert league == "20260004"
    q = []
    for n in range(offset, offset + size):
        turn = (6, 8, 18)[n % 3]
        request = sample(turn)
        q.append(batch.Question(number=n + 1, game=n + 1, turn=turn, prepared=prepare_review(request), dual=n % 2 == 0))
    return q, {h.id: h.name for h in request.roster}


def test_cli_preview_and_replay_without_connection_or_data(capsys, monkeypatch):
    main(["--size", "3"])
    assert "9 次" in capsys.readouterr().out and not records.ANSWERS.exists()
    for name in ("a", "b"):
        main(["--mock", "--size", "3", "--run", name])
    monkeypatch.setattr(batch, "sample", lambda *_: pytest.fail("复算不得重建题面"))
    main(["--run", "a", "--check"])
    main(["--compare", "a", "b"])
    current = batch.read("a")
    assert current.used == 9 and current.complete
    text, metrics = report.render(report.groups(current))
    assert "模拟模型" in text
    assert metrics["all"]["a · 按需回放"]["requests"] == 5
    assert metrics["all"]["a · 单 Agent"]["tokens"] is None
    out = records.directory("a", reports=True) / "report.md"
    out.write_text("不可覆盖")
    with pytest.raises(ValueError, match="复算结果不同"):
        report.write(report.groups(current))
    assert out.read_text() == "不可覆盖"


@pytest.mark.parametrize("args", [
    ["--live"], ["--live", "--run", "a"], ["--mock", "--live"], ["--max-calls", "3"],
    ["--run", "../a"], ["--live", "--run", "a", "--max-calls", "2", "--size", "1"],
    ["--run", "x", "--offset", "2"], ["--mock", "--run", "z", "--size", "0"],
    ["--check"], ["--mock", "--run", "z", "--low-effort"],
])
def test_unsafe_cli_never_opens_connection(args):
    with pytest.raises(SystemExit):
        main(args)


def test_ledger_rejects_edits_and_mixed_plans():
    main(["--mock", "--size", "2", "--run", "a"])
    main(["--mock", "--size", "2", "--run", "b", "--offset", "1"])
    with pytest.raises(ValueError, match="题面"):
        report.groups(batch.read("a"), batch.read("b"))
    path = records.directory("a") / "pairs.json"
    obj = json.loads(path.read_text())
    obj["batch"]["results"]["1"]["dual"]["reviews"][0]["refs"] = ["p1_contest"]
    path.write_text(json.dumps(obj))
    with pytest.raises(ValueError, match="摘要"):
        batch.read("a")
    obj["sha256"] = records.digest(obj["batch"])
    path.write_text(json.dumps(obj))
    with pytest.raises(ValueError, match="跨角色"):
        batch.read("a")


def test_offline_alignment_uses_only_the_frozen_display(monkeypatch):
    main(["--mock", "--size", "3", "--run", "view"])
    monkeypatch.setattr(batch, "sample", lambda *_: pytest.fail("不能重建题面"))
    alignment.main(["--run", "view", "--check"])
    current = batch.read("view")
    option = current.questions[0].prepared.options[0]
    opinion = current.results["1"]["dual"].reviews[1]
    assert opinion.option_id == option.id and opinion.role == "opponent"
    opinion.judgment = "对方英雄5可能绕后，我方中路留控"
    fact = PairFact(id=option.id + "_versus", role="opponent", text="英雄18后选对阵英雄5 3 局，英雄18一方 1 胜。")
    option.facts.append(fact)
    opinion.refs.append(fact.id)

    def audit():
        return alignment.audit(current)["dual"]

    assert audit()["aligned"] == 1 and audit()["problems"] == {}
    opinion.judgment = "对方英雄5可能绕后，我方对抗路留控"
    assert audit()["problems"] == {1: ["direct_mismatch"]}
    opinion.background_ref = opinion.refs.pop()
    assert audit()["direct"] == 0 and audit()["background"] == 1 and not audit()["problems"]
    opinion.judgment = "对方英雄5可能绕后，我方中路留控"
    assert audit()["problems"] == {1: ["misclassified"]}
    fact.text = "交手文字格式变更"
    assert audit()["problems"] == {1: ["unknown_format"]}
    opinion.judgment = "对方英雄50可能绕后，我方中路留控"
    assert audit()["problems"] == {1: ["opponent_actors"]}
    current.results["2"]["dual"].reviews[0].judgment = "发育路清线，发育路支援"
    assert audit()["problems"][2] == ["lineup_actors"]
    current.plan = batch.plan_key(current.questions)
    current.save()
    with pytest.raises(SystemExit) as failure:
        alignment.main(["--run", "view", "--check"])
    assert failure.value.code == 1


def test_background_cannot_duplicate_or_substitute_a_required_reference():
    main(["--mock", "--size", "3", "--run", "background"])
    current = batch.read("background")
    q = current.questions[0]
    result = current.results["1"]["dual"]
    opponent = result.reviews[1]
    opponent.background_ref = opponent.option_id + "_contest"
    with pytest.raises(ValueError, match="历史背景"):
        result.check(q, "dual")
    opponent.background_ref = opponent.option_id + "_versus"
    with pytest.raises(ValueError, match="跨角色"):
        result.check(q, "dual")
    opponent.refs.append(opponent.background_ref)
    with pytest.raises(ValueError, match="重复"):
        result.check(q, "dual")


def transport(monkeypatch, *, error=False, effort=None, expected_prompts=None):
    calls = []

    def endpoint(request):
        data = json.loads(request.content)
        name = data["text"]["format"]["name"]
        combined = name == "PairCombined"
        assert data["max_output_tokens"] == (4000 if combined else 2000)
        assert (data.get("reasoning") or {}).get("effort") == effort
        calls.append(name)
        if expected_prompts:
            expected = expected_prompts[name]
            assert [m["content"] for m in data["input"]] == [m.content for m in expected.messages]
            assert data["text"]["format"]["schema"] == expected.response_format["json_schema"]["schema"]
        if error:
            return httpx.Response(429, json={"error": {"message": "sensitive"}})
        payload = json.loads(data["input"][-1]["content"])
        option = payload["options"][0]
        output = {}
        for role, facts in option["facts"].items():
            if effort == "none" and not expected_prompts:
                schema = data["text"]["format"]["schema"]
                obj = schema["$defs"]["_" + role.title()] if combined else schema
                if data["model"] == "qwen4-max":
                    menu = payload["menus"][role]
                    assert set(obj["required"]) == set(menu)
                    assert {k: v["enum"] for k, v in obj["properties"].items()} == menu
                    output[role] = {k: v[0] for k, v in menu.items()}
                    continue
                refs = obj["properties"]["refs"]["items"]["enum"]
                expected = [key for item in payload["options"]
                            for key in item["facts"][role]]
                assert refs == expected
            if role == "lineup":
                actions = dict(setup="清线", follow="接团")
            else:
                schema = data["text"]["format"]["schema"]
                opponent = schema["$defs"]["_Opponent"] if combined else schema
                enemy = opponent["properties"]["enemy"]["anyOf"][0]["enum"][0]
                actions = dict(enemy=enemy, threat="包夹边路", counter="控河道")
            output[role] = dict(optionId=option["id"], refs=list(facts)[:3], focus=next(iter(option["lanes"])),
                                **actions, risk="敌方游走包夹", response="打野反蹲")
        if not combined:
            output, = output.values()
        return httpx.Response(200, json={
            "object": "response", "status": "completed", "id": "response",
            "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            "output": [{"id": "message", "type": "message", "role": "assistant", "content": [
                {"type": "output_text", "text": json.dumps(output), "annotations": []}]}],
        })

    monkeypatch.setattr(runner, "ObservedConnection", lambda src, cap:
                        ObservedConnection(src, cap, httpx.MockTransport(endpoint)))
    return calls


def test_http_boundary_and_cumulative_resume(monkeypatch):
    conn = ModelConnection("openai", "gpt-6-luna", "synthetic-key", "https://example.invalid")
    calls = transport(monkeypatch)
    qs, names = questions()
    for limit, expected in ((4, 3), (5, 3), (9, 9), (9, 9)):
        current = batch.Batch.create("live", qs, ["single", "dual"], conn, limit)
        asyncio.run(runner.collect(current, names, conn))
        assert current.used == len(calls) == expected
    assert calls.count("PairCombined") == 3
    assert sum(r.tokens for group in batch.read("live").results.values() for r in group.values()) == 135
    text, stats = report.render(report.groups(batch.read("live")))
    roles = stats["all"]["live · 双 Agent"]["roles"]
    assert roles["lineup"]["input"] == {"n": 3, "sum": 30} and roles["opponent"]["output"]["sum"] == 15
    assert roles["opponent"]["reasoning"] == {"n": 0, "sum": None}
    assert "30 / 3 | 15 / 3 | — | —" in text
    content = (records.directory("live") / "pairs.json").read_text()
    assert "synthetic-key" not in content and "example.invalid" not in content
    changed = batch.Batch.create("live", qs, ["dual"], conn, 9)
    with pytest.raises(ValueError, match="新批次"):
        asyncio.run(runner.collect(changed, names, conn))


def test_provider_failure_leaves_reservation_and_no_raw_error(monkeypatch):
    conn = ModelConnection("openai", "test", "synthetic-key", "https://example.invalid")
    calls = transport(monkeypatch, error=True)
    qs, names = questions(1)
    current = batch.Batch.create("failed", qs, ["single", "dual"], conn, 3)
    for _ in range(2):
        asyncio.run(runner.collect(current, names, conn))
    assert len(calls) == 1
    saved = batch.read("failed")
    assert saved.used == 3 and saved.results["1"]["dual"].ms is None
    assert saved.results["1"]["single"].failures["opponent"] == "model_error"
    assert "sensitive" not in saved.model_dump_json()
    with pytest.raises(SystemExit) as problem:
        main(["--run", "failed", "--check"])
    assert problem.value.code == 1 and (records.directory("failed", reports=True) / "report.md").exists()


def test_effort_is_explicit_and_resume_rejects_switch(monkeypatch):
    conn = ModelConnection("openai", "gpt-6-luna", "unused", "https://example.invalid")
    calls = transport(monkeypatch, effort="low")
    qs, names = questions(1)
    current = batch.Batch.create("low", qs, ["single", "dual"], conn, 3, low_effort=True)
    asyncio.run(runner.collect(current, names, conn))
    assert len(calls) == 3 and batch.read("low").effort == "low"
    assert "显式低推理" in report.render(report.groups(current))[0]
    with pytest.raises(ValueError, match="新批次"):
        asyncio.run(runner.collect(current.model_copy(update={"effort": None}), names, conn))
    with pytest.raises(ValueError, match="低推理"):
        batch.Batch.create("mock", qs, ["dual"], None, None, low_effort=True)


@pytest.mark.parametrize("provider,model", [
    ("qwen", "deepseek-v4.1-flash-1214"), ("qwen", "qwen4-max"),
    ("deepseek", "deepseek-flash"), ("deepseek", "deepseek-v4-pro"),
])
def test_short_reviews_bind_effort_and_role_specific_refs(monkeypatch, provider, model):
    conn = ModelConnection(provider, model, "unused")
    calls = transport(monkeypatch, effort="none")
    qs, names = questions(1)
    current = batch.Batch.create("short", qs, ["single", "dual"], conn, 3)
    asyncio.run(runner.collect(current, names, conn))
    assert sorted(calls) == ["PairCombined", "PairLineup", "PairOpponent"]
    assert batch.read("short").effort == "none"
    assert current.menu == (model == "qwen4-max")
    assert all(row.full for row in current.results["1"].values())
    assert ("独立Prompt" in report.render(report.groups(current))[0]) == current.menu
    assert "关闭思考" in report.render(report.groups(current))[0]
    assert ModelConnection(provider, model, "unused", "https://example.invalid").review_effort is None
    assert ModelConnection(provider, "other", "unused").review_effort is None
    with pytest.raises(ValueError, match="新批次"):
        asyncio.run(runner.collect(current.model_copy(update={"effort": None}), names, conn))


def test_qwen_common_prompt_matches_default_free_text_requests(monkeypatch):
    from bpmind.agent.review_prompts import build_request

    conn = ModelConnection("qwen", "qwen4-max", "unused")
    qs, names = questions(1)
    expected = {}
    for roles in (("lineup",), ("opponent",), ("lineup", "opponent")):
        req = build_request(qs[0].prepared, roles, names, concise=False, menu=False)
        expected[req.response_format["json_schema"]["name"]] = req
    calls = transport(monkeypatch, effort="none", expected_prompts=expected)
    current = batch.Batch.create("common", qs, ["single", "dual"], conn, 3, common_prompt=True)
    asyncio.run(runner.collect(current, names, conn))
    assert sorted(calls) == sorted(expected)
    saved = batch.read("common")
    assert saved.common_prompt and not saved.menu and saved.effort == "none"
    assert all(row.full for row in saved.results["1"].values())
    assert "通用提示词与自由短评" in report.render(report.groups(saved))[0]
    with pytest.raises(ValueError, match="新批次"):
        batch.Batch.create("common", qs, ["single", "dual"], conn, 3).resume()
    with pytest.raises(ValueError, match="独立Prompt"):
        batch.Batch.create("wrong", qs, ["dual"], None, None, common_prompt=True)
    with pytest.raises(SystemExit):
        main(["--mock", "--common-prompt", "--run", "wrong"])


def test_rejects_outdated_batch_settings():
    qs, _ = questions(1)
    data = batch.Batch.create("old", qs, ["dual"], None, None).model_dump(by_alias=True)
    for field in ("effort", "menu"):
        with pytest.raises(ValueError):
            batch.Batch.model_validate({k: v for k, v in data.items() if k != field})
    with pytest.raises(ValueError):
        batch.Batch.model_validate(dict(data, low_effort=True))


def test_review_menu_rejects_unknown_choices_and_preserves_abstentions():
    from bpmind.agent import review_choices

    qs, _ = questions(3)
    prepared = qs[-1].prepared
    fields = review_choices.fields(prepared, "opponent")
    menus = {"opponent": fields}
    item = {key: values[0] for key, values in fields.items()}
    for basis in fields["basis"][:-1]:
        decoded = review_choices.decode(dict(item, basis=basis), menus)
        prefix = decoded["optionId"] + "_"
        assert {prefix + "last", prefix + "contest"} <= set(decoded["refs"])
        assert all(ref.startswith(prefix) for ref in decoded["refs"])
    for changes in ({"basis": "p1|打野|p2_fit"}, {"riskPlan": "任意文本"}, {"counter": 0}, {"extra": "x"}):
        with pytest.raises(ValueError):
            review_choices.decode(dict(item, **changes), menus)
    declined = review_choices.decode(dict(item, basis="弃权"), menus)
    assert declined["optionId"] is None and not declined["refs"]
    with pytest.raises(ValueError):
        review_choices.decode({"opponent": item}, {**menus, "lineup": review_choices.fields(prepared, "lineup")})


def test_partial_and_interrupted_are_not_complete_opinions():
    main(["--mock", "--size", "3", "--run", "r"])
    current = batch.read("r")
    current.results["1"]["dual"] = batch.Result.interrupted("dual")
    row = current.results["2"]["single"]
    row.reviews.pop()
    row.failures["opponent"] = "deadline"
    _, metrics = report.render(report.groups(current))
    assert metrics["paired"]["完整交付"] == [1, 1, 1, 1.0]
    assert metrics["all"]["r · 双 Agent"]["latency_n"] == 2
    assert metrics["common"]["r · 单 Agent"]["n"] == 1


def test_small_sign_probabilities_and_uninformative_pairs():
    assert 0 < report.sign_test(2, 28) < 1e-6
    assert report.sign_test(0, 0) is None and report.sign_test(4, 4) == 1


def test_partial_usage_compares_only_pairs_measured_on_both_sides(monkeypatch):
    conn = ModelConnection("openai", "gpt-6-luna", "synthetic-key", "https://example.invalid")
    transport(monkeypatch)
    qs, names = questions()
    current = batch.Batch.create("missing", qs, ["single", "dual"], conn, 9)
    asyncio.run(runner.collect(current, names, conn))
    assert report._paired_usage(report.groups(current)) is None
    current.results["1"]["dual"] = batch.Result.interrupted("dual")
    single = current.results["2"]["single"]
    single.tokens = single.calls["combined"].tokens = None
    single.calls["combined"].usage = None
    single.reviews.pop()
    single.failures["opponent"] = "deadline"
    # 第 3 题可计量，即使有意见缺失也须保留其开销。
    last = current.results["3"]["single"]
    last.reviews.pop()
    last.failures["opponent"] = "invalid_reference"
    current.save()
    groups = report.groups(batch.read("missing"))
    _, metrics = report.render(groups)
    assert all(s["tokens"] is None for s in metrics["all"].values())
    page = report.write(groups) / "paired-usage.md"
    assert "1 / 3" in page.read_text()
    assert "单 Agent | 15 | 0 | 2" in page.read_text()
    assert "双 Agent | 30 | 1 | 1" in page.read_text()
    current.results["3"]["single"] = batch.Result.interrupted("single")
    assert "0 / 3" in report._paired_usage(report.groups(current))
    current.limits["single"] -= 1
    with pytest.raises(ValueError, match="总输出"):
        report.groups(current)


def test_replay_rejects_self_comparison_and_missing_evidence():
    main(["--mock", "--size", "3", "--run", "r"])
    current = batch.read("r")
    with pytest.raises(ValueError, match="两个不同批次"):
        report.groups(current, current)
    last = current.questions[2]
    last.prepared.options[0].facts = [f for f in last.prepared.options[0].facts if not f.id.endswith("_last")]
    current.plan = batch.plan_key(current.questions)
    current.save()
    with pytest.raises(ValueError, match="必引"):
        batch.read("r")
