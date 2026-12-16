"""盲评只收交集。评分顺序必须与呈现顺序一一对应。"""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from bpmind.model import store
from bpmind.model.connection import ModelConnection
from eval.agent import records
from eval.agent.pairs import batch, blind, judge, report, runner
from eval.agent.trace import ObservedConnection
from eval.tests.agent.test_pair_harness import questions


@pytest.fixture
def groups(tmp_path, monkeypatch):
    monkeypatch.setattr(records, "ANSWERS", tmp_path / "answers")
    monkeypatch.setattr(records, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(store, "current", lambda: pytest.fail("本地评分不应读取凭据"))
    qs, names = questions(4)
    current = batch.Batch.create("not-shared", qs, ["single", "dual"], None, None)
    asyncio.run(runner.collect(current, names))
    return report.groups(current)


def votes(x):
    return blind.Votes(**dict.fromkeys(blind.RUBRIC, x))


def test_anonymous_page_escapes_review_text_and_excludes_partial(groups):
    b = groups[0].batch
    b.results["1"]["dual"] = batch.Result.interrupted("dual")
    b.results["2"]["single"].reviews[0].risk = "</script><b>异常</b>"
    packet, key = blind.export(groups)
    assert blind.export(groups) == (packet, key)
    assert len(packet["items"]) == 3 and {n for n, _ in key.values()} == {2, 3, 4}
    assert len({reverse for _, reverse in key.values()}) == 2
    html = (report.directory(groups) / "blind.html").read_text()
    assert "</script><b>" not in html and r"\u003c/script>" in html
    assert "not-shared" not in html and "offline-script" not in html
    assert "comparison" not in json.dumps(packet) and "tokens" not in json.dumps(packet)
    for item in packet["items"]:
        assert set(item) == {"id", "source", "options", "A", "B"}
        assert all(view["refs"] for side in ("A", "B") for view in item[side])


def test_human_grading_rejects_duplicates_missing_and_other_ballots(groups):
    packet, key = blind.export(groups)
    ballot = blind.Ballot(packet=packet["packet"], rows=[
        blind.Rating(id=token, votes=votes("B" if reverse else "A")) for token, (_, reverse) in key.items()])
    ratings = blind.grade(ballot, packet, key)
    assert all(r["execution"] == "left" for r in ratings.values())
    assert "4 | 0 | 0 | 0 | 0 | 0" in blind.results(groups, ratings)
    for invalid in [dict(packet="changed"), dict(rows=ballot.rows[:-1]), dict(rows=ballot.rows[::-1]),
                    dict(rows=[ballot.rows[0]] * len(key))]:
        with pytest.raises(ValueError):
            blind.grade(ballot.model_copy(update=invalid), packet, key)
    with pytest.raises(ValueError):
        blind.Votes(grounding="A", pressure="skip", execution="B")


def test_order_swap_requires_consistent_judgment(groups):
    packet, _ = blind.export(groups)
    item = packet["items"][0]
    item["A"][0]["judgment"] = "A侧"
    first, second = (json.loads(judge.prompt(item, flip)[-1].content) for flip in (False, True))
    assert "id" not in first and first["A"] == second["B"] and first["B"] == second["A"]
    marks = [judge.Mark(votes=votes("A")), judge.Mark(votes=votes("B"))]
    marks[1].votes.pressure = "A"
    marks[0].votes.grounding = "skip"
    expected = {"grounding": "skip", "synergy": "right", "pressure": "unstable", "execution": "right"}
    assert judge.reconcile({"x": marks}, {"x": (10, True)}) == {10: expected}
    marks[0] = judge.Mark(error="deadline")
    assert set(judge.reconcile({"x": marks}, {"x": (10, True)})[10].values()) == {"missing"}


def test_model_judging_budget_and_resume_with_synthetic_transport(groups, monkeypatch):
    packet, key = blind.export(groups)
    requests = []
    conn = ModelConnection("openai", "mock-rating", "never-print", "https://example.invalid")
    monkeypatch.setattr(store, "current", lambda: SimpleNamespace(connection=conn))

    def response(request):
        body = json.loads(request.content)
        assert "not-shared" not in request.content.decode()
        assert body["max_output_tokens"] == judge.LIMIT
        requests.append(body)
        return httpx.Response(200, json={
            "object": "response", "status": "completed", "id": "rating",
            "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            "output": [{"id": "reply", "type": "message", "role": "assistant", "content": [
                {"type": "output_text", "text": votes("A").model_dump_json(), "annotations": []}]}],
        })

    monkeypatch.setattr(judge, "ObservedConnection", lambda src, cap:
                        ObservedConnection(src, cap, httpx.MockTransport(response)))
    for limit, count in ((3, 2), (8, 8), (8, 8)):
        asyncio.run(judge.judge(groups, packet, key, limit))
        assert len(requests) == count
    text = (report.directory(groups) / "model-ratings.md").read_text()
    assert "| 0 | 0 | 0 | 0 | 4 | 0 |" in text and "120 Token" in text
    assert "never-print" not in text
    private, = records.directory("not-shared").glob("judge-*.json")
    assert "never-print" not in private.read_text()
    monkeypatch.setattr(store, "current", lambda: pytest.fail("离线复算不能读取模型配置"))
    blind.main(["--run", "not-shared", "--model-ratings"])
    assert len(requests) == 8 and judge.rescore(groups, packet, key).read_text() == text
    raw = json.loads(private.read_text())
    raw["marks"][next(iter(key))][0]["votes"]["execution"] = "B"
    private.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="摘要"):
        judge.rescore(groups, packet, key)


def test_interrupted_pair_only_sends_unattempted_reverse_and_keeps_failed_first(groups, monkeypatch):
    packet, key = blind.export(groups)
    order = list(key)
    conn = ModelConnection("openai", "mock-rating", "unused", "https://example.invalid")
    monkeypatch.setattr(store, "current", lambda: SimpleNamespace(connection=conn))
    sent = []

    async def fake_rate(connection, item, swap):
        sent.append((item["id"], swap))
        if item["id"] == order[0]:
            await asyncio.sleep(0)
        if item["id"] == order[1]:
            return judge.Mark(error="model_error", ms=4)
        return judge.Mark(votes=votes("tie"), ms=5, tokens=10)

    monkeypatch.setattr(judge, "rate", fake_rate)
    asyncio.run(judge.judge(groups, packet, key, 8))
    assert sent == [(order[0], False), (order[1], False)]
    with pytest.raises(ValueError, match="尚未完成"):
        judge.rescore(groups, packet, key)
    with pytest.raises(ValueError, match="预算低于"):
        asyncio.run(judge.judge(groups, packet, key, 2))
    asyncio.run(judge.judge(groups, packet, key, 4))
    assert sent[-1] == (order[0], True)
    asyncio.run(judge.judge(groups, packet, key, 8))
    assert len(sent) == len(set(sent)) == 7 and (order[1], True) not in sent
    text = judge.rescore(groups, packet, key).read_text()
    assert "skipped 1" in text and "model_error 1" in text and "60 Token" in text


def test_missing_model_scores_do_not_open_connection_or_create_key(groups):
    with pytest.raises(SystemExit):
        blind.main(["--run", "not-shared", "--model-ratings"])
    with pytest.raises(SystemExit):
        blind.main(["--run", "not-shared", "--live", "--max-calls", "8"])
    assert not list(records.directory("not-shared").glob("blind-*"))
    with pytest.raises(ValueError):
        judge.Mark(votes=votes("tie"), error="deadline")
    with pytest.raises(ValueError):
        judge.Mark(error="pending", ms=100)
