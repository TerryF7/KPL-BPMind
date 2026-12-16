"""实时局面只取当年已结束系列赛的普通局，回放继续用冻结的参考样本。"""

import asyncio
import sqlite3
from contextlib import closing
from datetime import date

from fastapi.testclient import TestClient

from bpmind.api import app
from bpmind.history.lanes import with_match_lanes
from bpmind.model.prompts import model_snapshot
from bpmind.schemas import BPReference, Context
from bpmind.tools.legal_heroes import Citation, Lookup, lookup, verified_answer
from kpl_core.lanes import LANES, annual_lanes, match_lanes
from kpl_core.rules import TURNS


def test_local_catalog_uses_the_draft_cutoff_and_allows_retry(monkeypatch):
    dates = []
    sample = {"league": "test", "name": "合成全年", "games": 1, "counts": {"100": {"游走": 1}}}

    def load(before):
        dates.append(before)
        if len(dates) == 1:
            raise sqlite3.OperationalError("synthetic failure")
        return sample

    monkeypatch.setattr("bpmind.api.current_lanes", load)
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get("/api/ai/lanes").status_code == 503
        response = client.get("/api/ai/lanes")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == {"annual": sample, "decisionDate": dates[-1].isoformat()}
        assert client.get("/api/ai/lanes", headers={"origin": "https://example.com"}).status_code == 403


def test_whole_tournament_cutoff_and_invalid_lineups():
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE leagues(league_id, league_name, end_time);
            CREATE TABLE matches(league_id, match_key, start_time, end_time);
            CREATE TABLE games(match_key, game_key, order_status, win_camp);
            CREATE TABLE lineups(game_key, camp, hero_id, position_name);
            INSERT INTO leagues VALUES ('20260003','夏季赛','2026-09-13'),('20260004','年总','2026-11-15');
            INSERT INTO matches VALUES ('20260003',1,'2026-09-11','2026-09-12'),
                                       ('20260004',2,'2026-11-14','2026-11-16');
        """)
        for key in range(1, 6):
            db.execute("INSERT INTO games VALUES(?,?,?,1)",
                       (2 if key == 5 else 1, key, "blind_pick" if key == 4 else "turn_ranges"))
            for i in range(10):
                lane = LANES[i % 5]
                if key == 2 and i == 0:
                    lane = LANES[1]
                if key == 3 and i == 0:
                    continue
                db.execute("INSERT INTO lineups VALUES(?,?,?,?)", (key, 1 + i // 5, str(key * 10 + i), lane))
        assert match_lanes(db, date(2026, 9, 13))["games"] == 0
        summer = match_lanes(db, date(2026, 11, 16))
        assert summer["league"] == "20260003" and summer["games"] == 1
        assert set(summer["counts"]) == {str(i) for i in range(10, 20)}
        assert match_lanes(db, date(2026, 11, 17))["league"] == "20260004"
        assert annual_lanes(db, 2026, date(2026, 11, 16))["counts"] == summer["counts"]
        assert annual_lanes(db, 2026, date(2026, 11, 17))["games"] == 2
        assert annual_lanes(db, 2025, date(2026, 11, 17))["games"] == 0


def position():
    return Context(
        game=1, turn=6, team="B", side="red", kind="pick", phase="合成", bestOf=3, globalBP=True,
        gameVersion="合成", bpReference={"decisionDate": "2026-12-15"},
        history=[dict(side="blue" if camp == 1 else "red", kind=kind, heroId=str(i), hero=f"英雄{i}",
                      lanes=["中路"]) for i, (camp, kind) in enumerate(TURNS[:5], 1)],
        legalHeroes=[dict(id=str(i), name=f"英雄{i}", roles=["辅助"], lanes=["游走"]) for i in (6, 7)],
    )


def test_context_gaps_lookup_and_prompt_share_only_the_observed_lanes(monkeypatch):
    sample = dict(league="20260004", name="合成赛事", games=10,
                  counts={"5": {"打野": 3}, "6": {"发育路": 7, "中路": 1}})
    monkeypatch.setattr("bpmind.history.lanes.current_lanes", lambda _: sample)
    original = position()
    ctx = asyncio.run(with_match_lanes(original))
    assert original.legal_heroes[0].lanes == ["游走"]
    assert ctx.history[4].lanes == ["打野"] and ctx.history[0].lanes is None
    assert [h.lanes for h in ctx.legal_heroes] == [["发育路", "中路"], []]
    evidence = lookup(ctx, Lookup(lane="中路"), "call")
    assert [h.id for h in evidence.heroes] == ["6"] and evidence.unknownLaneCount == 1
    answer = verified_answer(ctx, evidence, Citation(callId="call", exampleHeroId="6"))
    assert "合成赛事 10 局" in answer.reply and "图鉴" not in answer.reply
    snapshot = asyncio.run(model_snapshot(ctx, include_relations=False))
    assert snapshot["legalHeroes"][0]["laneGames"] == [7, 1]
    assert snapshot["history"][4]["laneGames"] == [3]
    assert "打野" not in snapshot["laneGaps"]["blue"][0]
    assert snapshot["laneSample"]["games"] == 10


def test_replay_and_unavailable_database_never_fall_back_to_catalog(monkeypatch):
    def missing(_):
        raise OSError()

    monkeypatch.setattr("bpmind.history.lanes.current_lanes", missing)
    ctx = position()
    assert all(not h.lanes for h in asyncio.run(with_match_lanes(ctx)).legal_heroes)
    ctx.bp_reference = BPReference(decisionDate="2026-10-11", leagueId="20260004", matchIds=["1"])
    assert asyncio.run(with_match_lanes(ctx)) is ctx


def test_legal_list_separates_unseen_without_counting_them_as_lane_matches(monkeypatch):
    counts = {"7": {"打野": 2}, "8": {"游走": 6}}
    sample = dict(league="20260004", name="合成赛事", games=10, counts=counts)
    monkeypatch.setattr("bpmind.history.lanes.current_lanes", lambda _: sample)
    original = position()
    original.legal_heroes.append(original.legal_heroes[0].model_copy(update={"id": "8", "name": "英雄8"}))
    ctx = asyncio.run(with_match_lanes(original))
    for lane, example, count in [(None, "7", 3), ("打野", "7", 1), ("中路", None, 0)]:
        evidence = lookup(ctx, Lookup(lane=lane), "call")
        reply = verified_answer(ctx, evidence, Citation(callId="call", exampleHeroId=example)).reply
        seen, unseen = reply.split("【合法但参考期内未出场")
        assert f"共 {count} 名" in seen and "英雄6" not in seen
        assert "英雄6" in unseen and "英雄7" not in unseen and "英雄8" not in unseen
        assert ("英雄8" in seen) == (lane is None)
        assert ("英雄7" in seen) == (lane != "中路")
        if lane:
            assert f"未计入{lane}人数" in unseen
