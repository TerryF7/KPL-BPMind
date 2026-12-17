"""合成 BP 局面覆盖本地分路核对、连选推演及 HTTP / CLI 隔离。"""

import asyncio
import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bpmind.__main__ import main
from bpmind.api import app
from bpmind.draft.checks import LaneCheck, local_report
from bpmind.draft.lanes import double_pick, fitting_choices, side_gaps
from bpmind.model import connection, store as model_store
from bpmind.schemas import ChatRequest, Context
from bpmind.services import analysis, coach
from kpl_core.rules import TURNS


def position(turn=18):
    lanes = {
        1: iter([["对抗路"], ["打野"], ["中路", "发育路"], ["游走"], ["中路"]]),
        2: iter([["游走"], ["打野"], ["对抗路"], ["中路"]]),
    }
    sides = {1: "blue", 2: "red"}
    history = [
        {"side": sides[side], "kind": kind, "heroId": str(i + 100), "hero": f"合成英雄{i}",
         "lanes": next(lanes[side]) if kind == "pick" else ["游走"]}
        for i, (side, kind) in enumerate(TURNS[:turn - 1])
    ]
    side, kind = TURNS[turn - 1]
    return {
        "game": 1, "turn": turn, "side": sides[side], "team": "A" if side == 1 else "B",
        "kind": kind, "phase": "合成阶段", "bestOf": 5, "globalBP": True, "gameVersion": "合成",
        "history": history, "legalHeroes": [
            {"id": hid, "name": name, "roles": ["辅助"], "lanes": options}
            for hid, name, options in [
                ("201", "中单", ["中路"]), ("202", "射手", ["发育路"]), ("203", "游辅", ["游走"]),
                ("204", "摇摆", ["中路", "游走"]), ("205", "未知", []), ("206", "边路", ["对抗路"]),
                ("581", "形态甲", ["发育路"]), ("582", "形态乙", ["游走"]),
            ]
        ],
    }


@pytest.fixture
def client(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("本地核对不应读取模型连接或访问服务商")

    monkeypatch.setattr(model_store, "current", unexpected)
    monkeypatch.setattr(connection.ModelConnection, "client", unexpected)
    with TestClient(app, base_url="http://localhost") as session:
        yield session


def test_flexible_lanes_must_fit_the_same_plan():
    ctx = Context.model_validate(position())
    gaps = side_gaps(ctx, ctx.side)
    assert set(gaps) == {("中路", "游走"), ("发育路", "游走")}
    choices = list(fitting_choices(ctx, gaps))
    pairs = [tuple(h.id for h, _ in choice) for choice in choices]
    assert len(set(pairs)) == len(pairs)
    assert ("201", "202") not in pairs  # 两路分别可补，但不能同时补。
    assert ("581", "582") not in pairs
    assert ("203", "204") in pairs and ("202", "204") in pairs
    assert all(a != b for ((_, a), (_, b)) in choices)
    assert not any(h.id in {"205", "206"} for choice in choices for h, _ in choice)
    for hero in ctx.legal_heroes:
        partners = [b.id for (_, _), (b, _) in fitting_choices(ctx, gaps, anchor=hero)]
        assert sorted(partners) == sorted(other for pair in pairs if hero.id in pair for other in pair if other != hero.id)


def test_anchored_partner_lanes_match_the_next_turn_after_confirmation():
    draft = position()
    draft["legalHeroes"][2]["lanes"] = ["中路", "游走"]
    ctx = Context.model_validate(draft)
    anchor = ctx.legal_heroes[3]
    before = list(fitting_choices(ctx, side_gaps(ctx, "blue"), anchor=anchor))
    draft["turn"] += 1
    draft["history"].append(dict(kind="pick", side="blue", heroId=anchor.id, hero=anchor.name, lanes=anchor.lanes))
    draft["legalHeroes"].pop(3)
    updated = Context.model_validate(draft)
    after = list(fitting_choices(updated, side_gaps(updated, "blue")))
    assert before and [pair[-1] for pair in before] == [single[0] for single in after]


def test_only_the_first_of_consecutive_picks_offers_pairs():
    assert [n for n in range(1, 21) if double_pick(Context.model_validate(position(n)))] == [6, 8, 18]


def test_local_requests_and_plain_questions_skip_credentials(client):
    ctx = position()
    ctx["bpReference"] = {"decisionDate": "2026-09-05", "leagueId": "20260003", "matchIds": ["123"]}
    report = client.post("/api/ai/chat", json={"context": ctx, "check": "lineups"})
    assert report.status_code == 200 and set(report.json()) == {"reply"}
    assert "蓝方还缺中路、游走，或发育路、游走" in report.json()["reply"]
    assert "红方还缺发育路" in report.json()["reply"]
    messages = [{"role": "assistant", "content": "合成旧局面"}, {"role": "user", "content": "双方还缺哪些位置？"}]
    assert client.post("/api/ai/chat", json={"context": ctx, "messages": messages}).json() == report.json()

    result = client.post("/api/ai/chat", json={"context": ctx, "check": "fit", "heroId": "581"})
    text = result.json()["reply"]
    assert "形态甲走发育路" in text and "游辅" in text and "摇摆" in text
    assert "形态乙" not in text and "1 名候选缺少分路样本" in text
    text = client.post("/api/ai/chat", json={"context": ctx, "check": "fit", "heroId": "205"}).json()["reply"]
    assert "无法核对双选组合" in text


@pytest.mark.parametrize("turn,fields", [
    (18, {"check": "fit", "heroId": "999"}), (19, {"check": "fit", "heroId": "201"}),
    (18, {"check": "lineups", "heroId": "201"}), (18, {"check": "other"}),
    (18, {"check": "fit", "messages": [{"role": "user", "content": "不要发送"}]}),
])
def test_invalid_local_requests_cannot_fall_back_to_a_model(client, turn, fields):
    assert client.post("/api/ai/chat", json={"context": position(turn), **fields}).status_code == 422


def test_local_checks_reject_credential_overrides_and_foreign_origins(client):
    payload = {"context": position(), "check": "fit"}
    for headers, status in [({"x-bpmind-model": "offline"}, 422), ({"origin": "https://foreign.example"}, 403)]:
        assert client.post("/api/ai/chat", json=payload, headers=headers).status_code == status


def test_pair_count_and_example_limit_are_explicit(client):
    ctx = position()
    ctx["legalHeroes"] = [
        {"id": str(400 + i), "name": f"样例{i}", "roles": [], "lanes": ["中路", "游走"]}
        for i in range(6)
    ]
    msg = {"role": "user", "content": "本手谁能补位？"}
    response = client.post("/api/ai/chat", json={"context": ctx, "messages": [msg]})
    text = response.json()["reply"]
    assert "共 15 组双选可补齐五路" in text and "5 组示例" in text and text.count(" + ") == 5


def test_blind_game_blocked_and_bans_do_not_offer_picks(client):
    ctx = position(16)
    text = client.post("/api/ai/chat", json={"context": ctx, "check": "fit"}).json()["reply"]
    assert "本手为禁用" in text and "射手" not in text and "游辅" not in text
    ctx.update(game=7, bestOf=7)
    assert client.post("/api/ai/chat", json={"context": ctx, "check": "lineups"}).status_code == 422


def test_distinguishes_missing_data_conflict_and_empty_pool():
    ctx = position()
    ctx["legalHeroes"] = []
    assert "没有可同时" in local_report(LaneCheck(context=ctx, check="fit"))
    ctx["history"][4]["lanes"] = []
    assert "资料不足" in local_report(LaneCheck(context=ctx, check="fit"))
    ctx["history"][4]["lanes"] = ["打野"]
    assert "分路冲突" in local_report(LaneCheck(context=ctx, check="fit"))


def test_cli_final_pick_uses_only_the_requested_snapshot(client, tmp_path, capsys, monkeypatch):
    path = tmp_path / "local.json"
    body = {"context": position(20), "check": "fit"}
    path.write_text(json.dumps(body), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["bpmind", str(path), "--json"])
    main()
    reply = json.loads(capsys.readouterr().out)
    assert reply == client.post("/api/ai/chat", json=body).json()
    assert "2 名英雄可补齐五路" in reply["reply"]
    assert "射手" in reply["reply"] and "形态甲" in reply["reply"] and "形态乙" not in reply["reply"]


def test_dataset_queries_outside_project_directory(tmp_path):
    # 从其他目录启动，确认只读查询使用项目内的数据库。
    script = """
from kpl_core.dataset import connect
from bpmind.schemas import BPReference
from bpmind.tools.bp_relations import RelationLookup, hero_relations
from bpmind.tools.hero_lane_stats import HeroLaneLookup, lane_stats

db = connect()
assert db.execute("SELECT 1 FROM games LIMIT 1").fetchone()
db.close()
lookup = HeroLaneLookup(hero="墨子", league="20260003", start=None, end=None)
assert lane_stats(lookup)["rows"]
ref = BPReference.model_validate({"decisionDate": "2026-09-05", "leagueId": "20260003"})
assert hero_relations(ref, RelationLookup(hero="盾山", turn=None))["games"] > 0
"""
    subprocess.run([sys.executable, "-c", script], cwd=tmp_path, check=True)


def test_local_question_starts_without_loading_model_packages(tmp_path):
    # 用新进程避免其他测试预先导入 SDK，检查自然语言分流也能走轻量路径。
    path = tmp_path / "local.json"
    body = {"context": position(20), "messages": [{"role": "user", "content": "本手谁能补位？"}]}
    path.write_text(json.dumps(body), encoding="utf-8")
    script = """
import sys
from bpmind.__main__ import main
main()
assert {"openai", "langchain", "langgraph", "langchain_openai", "bpmind.agent"}.isdisjoint(sys.modules)
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(path), "--json"], cwd=Path(__file__).resolve().parents[2],
        check=True, stdout=subprocess.PIPE, text=True,
    )
    assert "2 名英雄可补齐五路" in json.loads(result.stdout)["reply"]


@pytest.mark.parametrize("operation", ["chat", "analysis", "probe"])
def test_local_check_can_finish_while_model_dependencies_load(monkeypatch, operation):
    # 暂停工作线程中的导入，验证同一事件循环能完成本地请求，且取消时尚未创建客户端。
    config = connection.ModelConnection("openai", "synthetic", "offline-only")
    ctx = Context.model_validate(position(20))
    monkeypatch.setattr(connection.ModelConnection, "client", lambda self: pytest.fail("不能访问服务商"))

    async def run():
        loop = asyncio.get_running_loop()
        started, resume = asyncio.Event(), threading.Event()

        def pause_import(*args):
            loop.call_soon_threadsafe(started.set)
            assert resume.wait(timeout=5), "模块导入阻塞了事件循环"

        monkeypatch.setattr(connection, "import_module", pause_import)
        if operation == "chat":
            request = ChatRequest(context=ctx, messages=[{"role": "user", "content": "请给本手建议"}])
            call = coach.answer(request, config)
        elif operation == "analysis":
            request = analysis.AnalysisRequest(context=ctx, recommendations=True, winEstimate=False)
            call = analysis.analyze(request, config)
        else:
            call = connection.probe_connection(config)
        pending = asyncio.create_task(call)
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            reply = await coach.consult(LaneCheck(context=ctx, check="fit"), lambda: pytest.fail("无需连接"))
            assert "2 名英雄可补齐五路" in reply.reply
            assert not pending.done()
        finally:
            pending.cancel()
            resume.set()
            with pytest.raises(asyncio.CancelledError):
                await pending

    asyncio.run(run())
