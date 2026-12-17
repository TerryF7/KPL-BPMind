"""普通局逐手会商。合成局面和模型，不读连接或真实赛事。"""

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from bpmind.agent.review_validation import RESPONSE_MODELS, verify_opinion
from bpmind.api import app
from bpmind.draft.decision import decision
from bpmind.draft.pair_review import compare_choices, prepare_review, review_route
from bpmind.model import store
from bpmind.model.connection import CoachError
from bpmind.schemas import DraftReviewRequest
from bpmind.services import coach
from kpl_core.rules import TURNS

PATH = "/api/ai/chat"
LINK = {"X-BPMind-Connection": "fixture"}


def turn_request(turn, strategy="dual", *, previous=False):
    picks = {5: "打野", 6: "对抗路", 7: "打野", 8: "发育路", 9: "对抗路", 10: "游走",
             17: "发育路", 18: "游走", 19: "中路", 20: "中路"}
    lanes = {101: "中路", 102: "游走", 103: "中路", 104: "对抗路", 105: "发育路", 106: "打野", 107: "中路"}
    history = [dict(heroId=str(n), hero=f"英雄{n}", side="blue" if camp == 1 else "red", kind=kind,
                    lanes=[picks[n]] if kind == "pick" else None)
               for n, (camp, kind) in enumerate(TURNS[:turn - 1], 1)]
    camp, kind = TURNS[turn - 1]
    blue = [101, 201, 202, 203, 204] if previous else []
    red = [301, 302, 303, 304, 305] if previous else []
    target = camp if kind == "pick" else 3 - camp
    roster = sorted(set(lanes).union(blue, red))
    pool = [h for h in roster if h not in (blue if target == 1 else red)]
    return DraftReviewRequest(mode="draftReview", strategy=strategy,
        blueSpent=list(map(str, blue)), redSpent=list(map(str, red)),
        roster=[{"id": str(h), "name": f"英雄{h}"} for h in [*range(1, turn), *roster]],
        context=dict(game=2 if previous else 1, bestOf=5, globalBP=True, gameVersion="合成", turn=turn,
                     side="blue" if camp == 1 else "red", kind=kind, phase="测试", history=history,
                     team="A" if camp == 1 else "B", sharedPickIds=[str(h) for h in pool if h not in blue + red],
                     legalHeroes=[dict(id=str(h), name=f"英雄{h}", roles=[], lanes=[lanes[h]] if h in lanes else [])
                                  for h in pool]))


@pytest.fixture
def client(monkeypatch):
    def unexpected(*args):
        pytest.fail("本地或无效会商不得读取模型连接")

    monkeypatch.setattr(store, "load", unexpected)
    monkeypatch.setattr(store, "current", unexpected)
    with TestClient(app, base_url="http://localhost") as session:
        yield session


@pytest.fixture
def calls(monkeypatch, client):
    calls = []

    def bind(*, response_format, max_tokens):
        schema = response_format["json_schema"]
        name = schema["name"]
        combined = name == "PairCombined"
        assert max_tokens == (4000 if combined else 2000)
        calls.append(name)

        async def invoke(messages):
            assert len(messages) == 2
            option = json.loads(messages[1].content)["options"][0]
            facts = option["facts"]
            assert set(facts) == ({"lineup", "opponent"} if combined else {name[4:].lower()})

            def choose(role):
                base = dict(optionId=option["id"], focus=next(iter(option["lanes"])),
                            refs=list(facts[role])[:3], risk="可能丢失视野", response="后撤守线")
                if role == "lineup":
                    return dict(base, setup="限制突进", follow="转线接应")
                obj = schema["schema"]["$defs"]["_Opponent"] if combined else schema["schema"]
                allowed = obj["properties"]["enemy"]
                enemy = None if allowed.get("type") == "null" else allowed["anyOf"][0]["enum"][0]
                return dict(base, enemy=enemy, threat="绕后施压", counter="保护后排")

            data = {r: choose(r) for r in facts} if combined else choose(next(iter(facts)))
            return AIMessage(content=json.dumps(data), response_metadata={"status": "completed"})

        return SimpleNamespace(ainvoke=invoke)

    @asynccontextmanager
    async def session(connection, *, max_tokens):
        assert connection.id == "fixture"
        yield SimpleNamespace(bind=bind)

    monkeypatch.setattr(store, "current", lambda expected: SimpleNamespace(
        connection=SimpleNamespace(id=expected, review_effort=None)))
    monkeypatch.setattr(coach, "model_session", session)
    return calls


@pytest.mark.parametrize("turn", range(1, 21))
@pytest.mark.parametrize("strategy", ["single", "dual"])
def test_review_all_turns(client, calls, turn, strategy):
    req = turn_request(turn, strategy)
    res = client.post(PATH, headers={**LINK, "Accept": "application/x-ndjson"}, json=req.model_dump(by_alias=True))
    frames = list(map(json.loads, res.iter_lines()))
    last = frames[-1]
    assert last["type"] == "answer" and last["trace"]["route"] == "draft_review"
    assert sorted(calls) == (["PairCombined"] if strategy == "single" else ["PairLineup", "PairOpponent"])
    route = last["answer"]["reviewRoute"]
    assert route["turn"] == turn and route["strategy"] == route["execution"] == strategy
    review = last["answer"]["pairReview"]
    assert review["status"] == "agree" and len(review["reviews"]) == 2
    assert [o["heroIds"] for o in review["options"]] == [o.hero_ids for o in decision(req.context).options[:3]]
    assert all(len(o["heroIds"]) == (2 if turn in (6, 8, 18) else 1) for o in review["options"])
    own, other = review["reviews"]
    assert ("p1_last" in other["refs"]) == (turn in (18, 19))
    if req.context.kind == "ban":
        assert own["judgment"].startswith("禁掉该英雄可") and other["judgment"].startswith("若对方拿到该英雄")
        assert "先选" in review["source"] and review["options"][0]["title"].startswith("禁用 ")
    if turn == 5:
        assert other["judgment"].startswith("对方可能")
    if turn in (7, 9, 19):
        assert f"已确认英雄{turn - 1}" in review["source"]
    if turn == 20:
        assert "蓝方已锁阵" in review["options"][0]["facts"][1]["text"]


def test_ban_uses_opponent_pool_and_checks_reserve(client, calls):
    req = turn_request(1, "adaptive", previous=True)
    result = prepare_review(req)
    first, second, _ = result.options
    assert first.hero_ids == ["101"] and first._contest_lanes == set()
    assert "不能留抢" in first.facts[0].text and "禁用后双方均不能选" in second.facts[0].text
    assert "封锁对方" in compare_choices(first, second, {h.id: h.name for h in req.roster})
    answer = client.post(PATH, headers=LINK, json=req.model_dump(by_alias=True)).json()
    assert answer["reviewRoute"]["execution"] == "dual" and len(calls) == 2
    req.context.shared_pick_ids.append("101")
    with pytest.raises(CoachError, match="共有池"):
        prepare_review(req)
    req.context.legal_heroes.pop(0)
    with pytest.raises(CoachError, match="合法池"):
        prepare_review(req)


def test_adaptive_known_differences_only(client, calls):
    req = turn_request(1, "adaptive")
    answer = client.post(PATH, headers=LINK, json=req.model_dump(by_alias=True)).json()
    assert answer["reviewRoute"]["execution"] == "single" and calls == ["PairCombined"]
    prepared = prepare_review(req)

    def path():
        return review_route(1, "adaptive", prepared).execution

    for option in prepared.options:
        option._team_games = {"lineup": 0, "opponent": 0}
    prepared.options[0]._contest_lanes = None
    prepared.options[1]._team_games["opponent"] = 7
    assert path() == "single"
    prepared.options[0]._team_games["lineup"] = 2
    assert path() == "dual"
    prepared.options[1]._team_games["lineup"] = 2
    assert path() == "single"
    prepared.options[0]._last_fits = 4
    assert path() == "single"
    prepared.options[1]._last_fits = 5
    assert path() == "dual"
    prepared.options = prepared.options[:1]
    assert path() == "single"


def test_explicit_strategy_no_history_and_local_fallback(client):
    old = turn_request(6).model_dump(by_alias=True)
    old.pop("strategy")
    old["mode"] = "pairReview"
    assert client.post(PATH, json=old).status_code == 422
    body = turn_request(11).model_dump(by_alias=True)
    for headers in ({}, {**LINK, "X-BPMind-Local-Only": "1"}):
        local = client.post(PATH, headers=headers, json=body).json()
        assert local["reviewRoute"]["execution"] == "local" and local["pairReview"]["status"] == "local"
    for change in ({"mode": "pairReview"}, {"strategy": None}, {"strategy": "free"}, {"messages": []}):
        assert client.post(PATH, json={**body, **change}).status_code == 422
    assert client.post(PATH, json={k: v for k, v in body.items() if k != "strategy"}).status_code == 422
    for hero in body["context"]["legalHeroes"]:
        hero["lanes"] = []
    empty = client.post(PATH, headers=LINK, json=body).json()
    assert empty["reviewRoute"]["execution"] == "local" and empty["pairReview"]["status"] == "empty"


@pytest.mark.parametrize("turn,change,error", [
    (1, {"enemy": "英雄5"}, "unconfirmed_enemy"),
    (5, {"enemy": "英雄5"}, "unconfirmed_enemy"),
    (11, {"threat": "已经抢下该路"}, "pick_stage"),
    (19, {"refs": ["p1_contest"]}, "missing_reference"),
    (20, {"counter": "再选打野补位"}, "pick_stage"),
    (20, {"threat": "对方中路仍空"}, "lane_conflict"),
])
def test_rejects_unavailable_actors_and_future_picks(turn, change, error):
    req = turn_request(turn)
    prepared = prepare_review(req)
    option = prepared.options[0]
    data = dict(optionId="p1", refs=[f.id for f in option.facts if f.role == "opponent"],
                enemy=next(iter(prepared._enemies), None) if req.context.kind == "pick" else None,
                focus=option.lanes[0], threat="施压", counter="转线接应", risk="视野不足", response="补充视野")
    with pytest.raises(ValueError, match=error):
        verify_opinion(prepared, "opponent", RESPONSE_MODELS["opponent"](**(data | change)), [])
