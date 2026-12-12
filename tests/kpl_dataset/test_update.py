"""用合成赛程验证增量更新，历史比赛取自发布库，不依赖网络或抓取缓存。"""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest

from data.kpl_dataset.sources.matches import INDEX, game_url, schedule_url
from data.kpl_dataset import __main__ as cli
from data.kpl_dataset.release.source import collect_new_games
from data.kpl_dataset.release.update import UpdateResult, update_release


RELEASE = Path(__file__).resolve().parents[2] / "data"
DATABASE = "kpl-data.sqlite3"
CORPUS = "kpl-data.jsonl"
GUIDE = "kpl-data.md"
LEAGUE = "20260888"
MATCH = "2026120101"
GAMES = [f"900000000_1_179610000{n}" for n in range(1, 8)]


def test_cli_updates_repository_data_by_default(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    archive = Mock()
    update = Mock(return_value=UpdateResult(0, (), 0))
    monkeypatch.setattr(cli, "Archive", archive)
    monkeypatch.setattr(cli, "update_release", update)

    cli.main(["update", "--offline"])

    archive.assert_called_once_with(RELEASE / "raw/kpl/responses.sqlite3", offline=True)
    update.assert_called_once_with(RELEASE, archive.return_value, since_year=2026)

@pytest.fixture
def legacy_release(tmp_path):
    # 旧版发布库的一局经录像核验的比赛。复制现有结构，避免维护另一份比赛表定义。
    tables = ("games", "lineups", "bp_evidence", "bp_actions", "bp_notes", "bp_precedence")
    with closing(sqlite3.connect((tmp_path / DATABASE).as_uri(), uri=True)) as db:
        db.execute("ATTACH DATABASE ? AS source", ((RELEASE / DATABASE).as_uri() + "?mode=ro",))
        gid, = db.execute("SELECT game_id FROM source.bp_evidence ORDER BY evidence_id LIMIT 1").fetchone()
        for table in tables:
            ddl, = db.execute("SELECT sql FROM source.sqlite_schema WHERE name = ?", (table,)).fetchone()
            db.execute(ddl)
            db.execute(f"INSERT INTO {table} SELECT * FROM source.{table} WHERE game_id = ?", (gid,))
        # 一次性迁移只需识别旧表及旧文档，也要支持原发布库已删掉该表的干净检出。
        db.execute("CREATE TABLE hero_changes (doc_id TEXT PRIMARY KEY, change_text TEXT)")
        db.execute("INSERT INTO hero_changes VALUES ('hero-change/fixture', '合成公告')")
        db.commit()
    historical = []
    with (RELEASE / CORPUS).open("rb") as stream:
        for line in stream:
            if gid.encode() in line and json.loads(line)["metadata"].get("game_id") == gid:
                historical.append(line)
    assert len(historical) == 2
    hero = b'{"doc_id":"hero-change/fixture","kind":"hero_change","text":"fixture","metadata":{},"sources":[]}\n'
    (tmp_path / CORPUS).write_bytes(historical[0] + hero + historical[1])
    (tmp_path / GUIDE).write_text("旧版数据集介绍\n", encoding="utf-8")
    return tmp_path, gid, historical


def fixture_game(seq):
    peak = seq == 7
    teams = [{"team_id": "12", "team_name": "合成乙队"}, {"team_id": "11", "team_name": "合成甲队"}]
    players = []
    for camp in (1, 2):
        for i in range(5):
            hid = 100 + (0 if peak else 10 * camp) + i
            players.append({"camp": camp, "team_id": teams[camp-1]["team_id"], "hero_id": hid,
                            "hero_name": f"英雄{hid}", "player_name": f"选手{camp}{i}",
                            "position_desc": "中路"})
    # 常规 20 手，英雄按接口顺序交错；第七局两边恰好选了相同的五名英雄。
    actions = []
    picks = {1: 0, 2: 0}
    for phase, sides in ((0, "1212"), (1, "122112"), (0, "212121"), (1, "2112")):
        for side in sides:
            camp = int(side)
            if phase == 1:
                hid = 100 + 10 * camp + picks[camp]
                picks[camp] += 1
            else:
                hid = 310 + len(actions)
            actions.append({"camp": camp, "is_ban_or_pick": phase, "hero_id": hid, "hero_name": f"英雄{hid}"})
    return {"code": 200, "data": {
        "battle_id": GAMES[seq - 1], "battle_seq": seq, "status": 2, "win_camp": 2,
        "game_duration": 940000, "camp1": teams[0], "camp2": teams[1],
        "battle_player_list": players, "bp_list": [] if peak else actions,
    }}


class OfficialFixture:
    def __init__(self):
        self.calls = []
        self.league = {"league_id": LEAGUE, "year": 2026, "league_name": "合成 KPL 杯",
                       "league_type_name": "kpl", "start_time": "2026-12-01 00:00:00", "status": 1}
        self.match = {
            "match_id": MATCH, "league_id": LEAGUE, "match_stage_desc": "总决赛", "status": 2, "bo": 7,
            "start_time": "2026-12-01 18:00:00", "camp1": {"team_id": "11", "score": 4},
            "camp2": {"team_id": "12", "score": 3},
            "match_battle_video_list": [{"battle_id": gid, "battle_seq": i} for i, gid in enumerate(GAMES, 1)],
        }
        self.responses = {
            INDEX: {"code": 200, "results": [self.league]},
            schedule_url(LEAGUE): {"code": 200, "results": [self.match]},
            **{game_url(gid): fixture_game(i) for i, gid in enumerate(GAMES, 1)},
        }

    def fetch(self, url, *, refresh=False, validate=None):
        self.calls.append(url)
        response = self.responses[url]  # 任何赛事目录、赛程、小局以外的接口都会导致测试失败。
        if isinstance(response, Exception):
            raise response
        raw = json.dumps(response, ensure_ascii=False).encode()
        if validate:
            validate(raw)
        return raw


def fingerprints(directory):
    return {name: hashlib.sha256((directory / name).read_bytes()).hexdigest()
            for name in (DATABASE, CORPUS, GUIDE)}


def test_incremental_update_retry_migration_and_noop(legacy_release):
    directory, old_gid, old_lines = legacy_release
    api = OfficialFixture()
    last = api.responses[game_url(GAMES[-1])]["data"]
    last["status"] = api.match["status"] = 1
    api.match["camp1"]["score"] = 3

    update_release(directory, api)
    with closing(sqlite3.connect(directory / DATABASE)) as db:
        assert db.execute("SELECT count(*) FROM games WHERE match_id=?", (MATCH,)).fetchone() == (6,)
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='hero_changes'").fetchall()
        assert db.execute("SELECT COUNT(*) FROM bp_evidence WHERE game_id=?", (old_gid,)).fetchone()[0] > 0
        assert db.execute("SELECT blue_team_id,red_team_id,win_camp FROM games WHERE game_id=?",
                          (GAMES[0],)).fetchone() == ("12", "11", 2)
        assert db.execute("SELECT camp,action,hero_id FROM bp_actions WHERE game_id=? ORDER BY source_order LIMIT 2",
                          (GAMES[0],)).fetchall() == [(1, "ban", "310"), (2, "ban", "311")]

    last["status"] = api.match["status"] = 2
    api.match["camp1"]["score"] = 4
    api.calls.clear()
    update_release(directory, api)
    assert game_url(GAMES[-1]) in api.calls
    with closing(sqlite3.connect(directory / DATABASE)) as db:
        assert db.execute("SELECT is_peak_showdown,bp_coverage FROM games WHERE game_id=?",
                          (GAMES[-1],)).fetchone() == (1, "blind_pick")
        assert db.execute("SELECT COUNT(*),COUNT(DISTINCT hero_id) FROM lineups WHERE game_id=?",
                          (GAMES[-1],)).fetchone() == (10, 5)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()

    raw = (directory / CORPUS).read_bytes()
    assert all(line in raw.splitlines(keepends=True) for line in old_lines)
    docs = [json.loads(line) for line in raw.splitlines()]
    by_id = {d["doc_id"]: d for d in docs}
    assert len(docs) == len(by_id) == 15  # 旧局两条、六局各两条、巅峰一条
    assert {d["kind"] for d in docs} == {"result", "bp"}
    assert f"game:{GAMES[-1]}:bp" not in by_id
    assert by_id[f"game:{GAMES[0]}:result"]["metadata"]["blue_team_id"] == "12"
    assert "1 蓝方禁英雄310；2 红方禁英雄311" in by_id[f"game:{GAMES[0]}:bp"]["text"]
    guide = (directory / GUIDE).read_text(encoding="utf-8")
    for kind in ("bp", "result"):
        assert f"game:{GAMES[-2]}:{kind}" in guide

    published = fingerprints(directory)
    api.calls.clear()
    update_release(directory, api)
    assert set(api.calls) <= {INDEX, schedule_url(LEAGUE)}
    assert fingerprints(directory) == published


@pytest.mark.parametrize("failure", ["fetch", "publish"])
def test_failure_does_not_publish_partial_release(legacy_release, monkeypatch, failure):
    directory, _, _ = legacy_release
    api = OfficialFixture()
    if failure == "fetch":
        api.responses[game_url(GAMES[2])] = OSError("合成故障")
    else:
        # 模拟第一个文件已替换、第二个尚未替换时的磁盘错误。
        replace = os.replace
        failed = False
        def interrupt_once(src, dst):
            nonlocal failed
            if not failed and dst == directory / CORPUS:
                failed = True
                raise OSError("合成故障")
            return replace(src, dst)
        monkeypatch.setattr(os, "replace", interrupt_once)
    before = fingerprints(directory)
    with pytest.raises((OSError, RuntimeError), match="合成故障"):
        update_release(directory, api)
    assert fingerprints(directory) == before


def test_unpublished_detail_and_missing_duration(legacy_release):
    directory, _, _ = legacy_release
    api = OfficialFixture()
    missing_id, settled_id = GAMES[:2]
    api.responses[game_url(missing_id)] = {"code": 200, "data": None}
    del api.responses[game_url(settled_id)]["data"]["game_duration"]

    first = update_release(directory, api)
    assert first.added_games == len(GAMES) - 1
    with closing(sqlite3.connect(directory / DATABASE)) as db:
        assert db.execute("SELECT 1 FROM games WHERE game_id=?", (missing_id,)).fetchone() is None
        assert db.execute("SELECT duration_ms FROM games WHERE game_id=?", (settled_id,)).fetchone() == (None,)

    api.responses[game_url(missing_id)] = fixture_game(1)
    api.calls.clear()
    assert update_release(directory, api).added_games == 1
    assert game_url(missing_id) in api.calls and game_url(settled_id) not in api.calls

    # 第 1 局晚于其他局发布详情，补收后仍应紧挨第 2 局之前。
    with (directory / CORPUS).open(encoding="utf-8") as stream:
        series_docs = [doc["doc_id"] for doc in map(json.loads, stream) if doc["metadata"]["match_id"] == MATCH]
    expected = [f"game:{gid}:{kind}" for gid in GAMES[:-1] for kind in ("result", "bp")]
    assert series_docs == [*expected, f"game:{GAMES[-1]}:result"]


def test_verified_schedule_only_accepts_original_or_corrected_slot():
    # 合成赛程的第 2 局原被列为第 1 局，且挂在另一场系列赛。两处修订必须成对生效。
    api = OfficialFixture()
    old_match = "2026120102"
    api.match["match_battle_video_list"] = [{"battle_id": GAMES[1], "battle_seq": 1}]
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE games (game_id, league_id, match_id, game_number);
            CREATE TABLE data_corrections (game_id, target, field, old_value, new_value);
        """)
        db.execute("INSERT INTO games VALUES (?, ?, ?, 2)", (GAMES[1], LEAGUE, MATCH))
        db.executemany("INSERT INTO data_corrections VALUES (?, 'games', ?, ?, ?)", [
            (GAMES[1], "match_id", old_match, MATCH),
            (GAMES[1], "game_number", "1", "2"),
        ])
        api.match["match_id"] = old_match
        assert not list(collect_new_games(db, api.fetch))
        api.match["match_id"] = MATCH
        with pytest.raises(ValueError, match="对应多个赛事、系列赛或局号"):
            list(collect_new_games(db, api.fetch))
        api.match["match_battle_video_list"][0]["battle_seq"] = 2
        assert not list(collect_new_games(db, api.fetch))
        assert game_url(GAMES[1]) not in api.calls


@pytest.mark.parametrize(("case", "reason"), [
    ("same_team", "战队 ID 相同"),
    ("mirror", "双方阵容有重复英雄"),
    ("duplicate_ban", "重复禁选"),
    ("duplicate_pick", "重复禁选"),
    ("pick_camp", "Pick 与最终阵容不符"),
    ("pick_id", "Pick 与最终阵容不符"),
    ("pick_name", "Pick 与最终阵容不符"),
    ("banned_player", "禁用的英雄.*出现在最终阵容"),
    ("blind_mismatch", "Pick 与最终阵容不符"),
])
def test_contradictory_game_blocks_release(legacy_release, case, reason):
    directory, _, _ = legacy_release
    api = OfficialFixture()
    # 在多局合成赛程的后续局注入矛盾，验证已暂存的其他局也不会发布。
    gid = GAMES[-1] if case == "blind_mismatch" else GAMES[2]
    detail = api.responses[game_url(gid)]["data"]
    actions = detail["bp_list"]
    if case == "same_team":
        detail["camp2"]["team_id"] = int(detail["camp1"]["team_id"])
    elif case == "mirror":
        detail["battle_player_list"][5].update(hero_id=110, hero_name="英雄110")
    elif case == "duplicate_ban":
        actions[1].update(hero_id=310, hero_name="英雄310")
    elif case == "duplicate_pick":
        actions[6] = actions[5].copy()
    elif case == "pick_camp":
        actions[4]["camp"] = 2
    elif case == "pick_id":
        actions[4]["hero_id"] = 999
    elif case == "pick_name":
        actions[4]["hero_name"] = "合成错名"
    elif case == "banned_player":
        # 即便 Pick 数据全部缺失，仍能从最终阵容发现已禁英雄登场。
        actions[:] = [dict(actions[0], hero_id=120, hero_name="英雄120")]
    elif case == "blind_mismatch":
        actions.append({"camp": 1, "is_ban_or_pick": 1, "hero_id": 999, "hero_name": "英雄999"})

    before = fingerprints(directory)
    with pytest.raises(ValueError, match=f"小局 {gid}.*{reason}"):
        update_release(directory, api)
    assert fingerprints(directory) == before


def test_partial_actions_unknown_fields_and_blind_picks(legacy_release):
    directory, _, _ = legacy_release
    api = OfficialFixture()
    partial, empty, blind = GAMES[0], GAMES[1], GAMES[-1]
    detail = api.responses[game_url(partial)]["data"]
    players = detail["battle_player_list"]
    players[0].update(player_name="  未知 ", position_desc=" ")
    players[1].update(player_name="  ", position_desc=" 未知 ")
    players[2].update(player_name="  合成选手 ", position_desc=" 游走 ")
    actions = detail["bp_list"]
    actions[0].update(hero_id=0, hero_name="")
    actions[1].update(hero_id=0, hero_name="")
    del actions[5:]

    # 没有动作和赛制依据时保留阵容，不能仅凭镜像英雄推断盲选。
    unclassified = api.responses[game_url(empty)]["data"]
    unclassified["battle_player_list"] = fixture_game(7)["data"]["battle_player_list"]
    unclassified["bp_list"] = []
    api.responses[game_url(blind)]["data"]["bp_list"] = [
        {"camp": c, "is_ban_or_pick": 1, "hero_id": 100, "hero_name": "英雄100"} for c in (1, 2)
    ]

    result = update_release(directory, api)
    assert result.added_games == len(GAMES)
    with closing(sqlite3.connect(directory / DATABASE)) as db:
        assert db.execute("SELECT player_name,position_name FROM lineups WHERE game_id=? "
                          "ORDER BY camp,hero_id LIMIT 3", (partial,)).fetchall() == [
            (None, None), (None, None), ("合成选手", "游走"),
        ]
        assert db.execute("SELECT source_order,hero_id FROM bp_actions WHERE game_id=? ORDER BY source_order",
                          (partial,)).fetchall() == [(1, None), (2, None), (3, "312"), (4, "313"), (5, "110")]
        assert db.execute("SELECT is_peak_showdown,bp_coverage FROM games WHERE game_id IN (?,?,?) "
                          "ORDER BY game_number", (partial, empty, blind)).fetchall() == [
            (0, "partial_api"), (None, "lineup_only"), (1, "blind_pick"),
        ]
        assert not db.execute("SELECT 1 FROM bp_actions WHERE game_id IN (?,?)", (empty, blind)).fetchone()
    docs = {d["doc_id"]: d for d in map(json.loads, (directory / CORPUS).read_bytes().splitlines())}
    assert "英雄110，英雄111，英雄112（合成选手、游走）" in docs[f"game:{partial}:result"]["text"]
    assert "5 蓝方选英雄110" in docs[f"game:{partial}:bp"]["text"]
    assert all(f"game:{gid}:bp" not in docs for gid in (empty, blind))


def test_schedule_view_is_published_once_without_new_games(legacy_release):
    directory, _, historical = legacy_release
    api = OfficialFixture()
    # 模拟已有修订记录表、尚未加入赛程视图的上一版库。
    with closing(sqlite3.connect(directory / DATABASE)) as db:
        db.execute("DROP TABLE hero_changes")
        with closing(sqlite3.connect((RELEASE / DATABASE).as_uri() + "?mode=ro", uri=True)) as source:
            ddl, = source.execute("SELECT sql FROM sqlite_schema WHERE name='data_corrections'").fetchone()
        db.execute(ddl)
        db.commit()
    (directory / CORPUS).write_bytes(b"".join(historical))
    result = update_release(directory, api, since_year=2027)
    assert result.added_games == 0 and result.changed_files == (DATABASE, GUIDE)
    with closing(sqlite3.connect(directory / DATABASE)) as db:
        assert not db.execute("SELECT * FROM schedule_issues WHERE resolved=1").fetchall()
    before = fingerprints(directory)
    assert not update_release(directory, api, since_year=2027).changed_files
    assert fingerprints(directory) == before
