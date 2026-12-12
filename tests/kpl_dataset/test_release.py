"""离线验收仓库 data/ 中发布的 SQLite、RAG 语料和数据集介绍。"""

import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path

import pytest

from data.kpl_dataset.__main__ import main
from data.kpl_dataset.release.export import _game_documents
from data.kpl_dataset.release.hero_lanes import query_hero_lanes


DATA = Path(__file__).resolve().parents[2] / "data"
DATABASE = DATA / "kpl-data.sqlite3"
CORPUS = DATA / "kpl-data.jsonl"
GUIDE = DATA / "kpl-data.md"


@pytest.fixture(scope="module")
def db():
    connection = sqlite3.connect(DATABASE.as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
    finally:
        connection.close()


def test_database_integrity_and_game_coverage(db):
    assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert not db.execute("PRAGMA foreign_key_check").fetchall()
    # 用 games 作起点，同时检出完全没有阵容的小局和某一侧人数错误的小局。
    assert not db.execute("""
        SELECT g.game_id
        FROM games g LEFT JOIN lineups p USING (game_id)
        GROUP BY g.game_id
        HAVING count(p.hero_id) <> 10 OR sum(p.camp = 1) <> 5 OR sum(p.camp = 2) <> 5
    """).fetchall()
    assert not db.execute("""
        SELECT g.game_id FROM games g
        WHERE (g.bp_coverage IN ('blind_pick', 'lineup_only')) =
              EXISTS (SELECT 1 FROM bp_actions a WHERE a.game_id = g.game_id)
    """).fetchall()


def values_by_game(rows):
    values = defaultdict(set)
    for game_id, value in rows:
        values[game_id].add(value)
    return values


SIDES = {1: "蓝方", 2: "红方"}
VERBS = {"ban": "禁", "pick": "选"}


def assert_lineup_text(db, gid, lines):
    sides = defaultdict(list)
    for row in db.execute("SELECT * FROM lineups WHERE game_id = ?", (gid,)):
        details = "、".join(x for x in (row["player_name"], row["position_name"]) if x)
        sides[row["camp"]].append(row["hero_name"] + (f"（{details}）" if details else ""))
    for camp, side in SIDES.items():
        prefix = side + "最终阵容："
        found = [line.removeprefix(prefix).removesuffix("。") for line in lines if line.startswith(prefix)]
        assert len(found) == 1 and sorted(found[0].split("，")) == sorted(sides[camp]), (gid, side)


def assert_bp_text(db, gid, lines):
    api = []
    video = defaultdict(list)
    for row in db.execute("SELECT * FROM bp_actions WHERE game_id = ? ORDER BY source_order", (gid,)):
        hero = row["hero_name"] or "（英雄未知）"
        action = SIDES[row["camp"]] + VERBS[row["action"]] + hero
        if row["origin"] in {"api", "api_verified_window"}:
            api.append(f"{row['source_order']} {action}")
        start, end = row["verified_order_from"], row["verified_order_to"]
        if start is not None:
            window = f"录像第{start}手" if start == end else f"录像第{start}–{end}手区间（内部先后未知）"
            video[window].append(action)

    api_prefix = "腾讯接口数组位置（实际锁定顺序仅在有录像证据时确认）："
    api_lines = [line for line in lines if line.startswith("腾讯接口数组位置")]
    assert api_lines == ([api_prefix + "；".join(api) + "。"] if api else []), gid

    reported = {}
    for line in lines:
        if line.startswith("录像第"):
            window, actions = line.removesuffix("。").split("：", 1)
            assert window not in reported, (gid, window)
            reported[window] = sorted(re.sub("（另见[^）]*）", "", actions).split("、"))
    assert reported == {window: sorted(actions) for window, actions in video.items()}, gid


def test_jsonl_documents_match_their_database_records(db):
    games = {r["game_id"]: r for r in db.execute("""
        SELECT * FROM games
        ORDER BY julianday(series_start) IS NULL, julianday(series_start), match_id,
                 game_number IS NULL, game_number, game_id
    """)}
    assert not db.execute("SELECT 1 FROM sqlite_schema WHERE name = 'hero_changes'").fetchall()
    lineup_heroes = values_by_game(db.execute("SELECT game_id, hero_id FROM lineups"))
    bp_heroes = values_by_game(db.execute(
        "SELECT game_id, hero_id FROM bp_actions WHERE hero_id IS NOT NULL"
    ))
    evidence = values_by_game(db.execute("SELECT game_id, evidence_id FROM bp_evidence"))
    video_urls = values_by_game(db.execute("SELECT game_id, video_url FROM bp_evidence WHERE video_url IS NOT NULL"))
    expected = []
    for gid, game in games.items():
        expected.append(f"game:{gid}:result")
        if game["bp_coverage"] not in {"blind_pick", "lineup_only"}:
            expected.append(f"game:{gid}:bp")
    assert games

    with CORPUS.open(encoding="utf-8") as stream:
        for number, (line, expected_id) in enumerate(zip(stream, expected, strict=True), 1):
            doc = json.loads(line)
            doc_id, kind, meta = doc["doc_id"], doc["kind"], doc["metadata"]
            assert doc_id == expected_id, (number, doc_id, expected_id)
            assert doc["text"].strip() and isinstance(doc["sources"], list), doc_id
            assert kind in {"result", "bp"}, doc_id
            gid = meta["game_id"]
            game = games[gid]
            assert doc_id == f"game:{gid}:{kind}"
            assert meta["usage"] == "retrospective", doc_id
            assert game["game_url"] in doc["sources"], doc_id
            for key in ("league_id", "match_id", "series_start", "game_number", "blue_team_id", "red_team_id",
                        "blue_team", "red_team", "bp_coverage", "is_peak_showdown"):
                # 导出时省略值为 NULL 的字段，保留巅峰对决等标记的未知状态。
                assert meta.get(key) == game[key], (doc_id, key)
            heroes = lineup_heroes[gid] if kind == "result" else bp_heroes[gid]
            assert sorted(meta["hero_ids"]) == sorted(heroes), doc_id
            if kind == "bp":
                assert sorted(meta["evidence_ids"]) == sorted(evidence[gid]), doc_id
                assert video_urls[gid].issubset(doc["sources"]), doc_id
                assert_bp_text(db, gid, doc["text"].splitlines())
            else:
                assert_lineup_text(db, gid, doc["text"].splitlines())


def test_guide_links_and_replay_example():
    guide = GUIDE.read_text(encoding="utf-8")
    assert f"]({DATABASE.name})" in guide and f"]({CORPUS.name})" in guide
    # 数据介绍直接给出 JSONL 行号，因此换版后也要确认读者能找到同一局。
    references = re.findall(r"`doc_id = ([^`]+)` · JSONL 第 (\d+) 行\n(.*?)(?=^##+ |\Z)",
                            guide, re.MULTILINE | re.DOTALL)
    assert len(references) == 2
    assert {ref.rsplit(":", 1)[-1] for ref, _, _ in references} == {"result", "bp"}
    assert len({ref.rsplit(":", 1)[0] for ref, _, _ in references}) == 1
    expected = {}
    for doc_id, number, section in references:
        quote = "".join(line[2:].removesuffix("\\") for line in section.splitlines() if line.startswith("> "))
        assert quote and int(number) not in expected
        expected[int(number)] = (doc_id, quote)
    with CORPUS.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if number in expected:
                doc = json.loads(line)
                assert (doc["doc_id"], "".join(doc["text"].splitlines())) == expected.pop(number)
            if not expected:
                break
    assert not expected


def test_hero_lane_query_keeps_rare_and_missing_roles_with_combined_filters(tmp_path, capsys):
    database = tmp_path / "lanes.sqlite3"
    with closing(sqlite3.connect(database)) as connection:
        connection.executescript("""
            CREATE TABLE games (
                game_id TEXT PRIMARY KEY, league_id TEXT, series_start TEXT, league_name TEXT
            );
            CREATE TABLE lineups (
                game_id TEXT, camp INTEGER, hero_id TEXT, hero_name TEXT, position_name TEXT,
                PRIMARY KEY (game_id, camp, hero_id)
            );
            INSERT INTO games VALUES
                ('start', '101', '2026-06-01 18:00:00', '合成夏季赛'),
                ('end', '101', '2026-06-30 19:00:00', '合成夏季赛'),
                ('blank', '101', '2026-06-12 18:00:00', '合成夏季赛'),
                ('before', '101', '2026-05-31 18:00:00', '合成夏季赛'),
                ('other', '102', '2026-06-14 18:00:00', '合成杯赛'),
                ('unknown-date', '101', NULL, '合成夏季赛');
            INSERT INTO lineups VALUES
                ('start', 1, '10', '合成英雄', '游走'),
                ('start', 2, '10', '合成英雄', '中路'),
                ('end', 1, '10', '合成英雄', '游走'),
                ('end', 2, '10', '合成英雄', NULL),
                ('blank', 1, '10', '合成英雄', ' '),
                ('before', 1, '10', '合成英雄', '打野'),
                ('other', 1, '10', '合成英雄', '打野'),
                ('unknown-date', 1, '10', '合成英雄', '打野'),
                ('end', 2, '20', '另一英雄', '中路');
        """)
    main(["hero-lanes", "--db", str(database), "--hero-name", "合成英雄",
          "--league-id", "101", "--start", "2026-06-01", "--end", "2026-06-30"])

    rows = json.loads(capsys.readouterr().out)
    assert [(row["position_name"], row["appearances"]) for row in rows] == [
        ("游走", 2), ("中路", 1), (None, 2),
    ]
    assert [row["share_of_known"] for row in rows] == [2 / 3, 1 / 3, None]
    assert {(row["hero_id"], row["total_appearances"], row["known_appearances"],
             row["missing_appearances"]) for row in rows} == {("10", 5, 3, 2)}

    main(["hero-lanes", "--db", str(database), "--hero-id", "10", "--start", "2027-01-01"])
    assert json.loads(capsys.readouterr().out) == []


def test_schedule_review_requires_matching_corrections_and_preserves_unknown_flags():
    # 合成赛程。第 1 局误挂上一场，另有一个重复局号与一条未知标记。
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.executescript("""
            CREATE TABLE games (game_id, league_id, match_id, game_number, issue_flags);
            INSERT INTO games VALUES
                ('a', 'cup', '1', 1, 'score_slot_count_mismatch'),
                ('b', 'cup', '2', 1, 'duplicate_game_number,score_slot_count_mismatch'),
                ('c', 'cup', '3', 2, 'duplicate_game_number'),
                ('d', 'cup', '4', 2, 'duplicate_game_number,other'),
                ('e', 'cup', '5', 1, 'score_slot_count_mismatch'),
                ('f', 'cup', '6', 1, NULL);
            CREATE TABLE data_corrections (game_id, target, row_key, field, old_value, new_value, source_url);
            INSERT INTO data_corrections VALUES
                ('b', 'games', '', 'match_id', '1', '2', 'https://example.org/b'),
                ('c', 'games', '', 'game_number', '1', '2', 'https://example.org/c'),
                ('d', 'games', '', 'game_number', '1', '2', 'https://example.org/d');
        """)
        connection.execute((DATA / "kpl_dataset/release/schedule_issues.sql").read_text(encoding="utf-8"))
        query = "SELECT game_id, resolved FROM schedule_issues"
        assert dict(connection.execute(query)) == {"a": 1, "b": 1, "c": 1, "d": 0, "e": 0}
        connection.execute("UPDATE data_corrections SET source_url='  ' WHERE game_id IN ('b', 'c')")
        assert not any(dict(connection.execute(query)).values())
        connection.execute("UPDATE data_corrections SET source_url='https://example.org/review'")
        connection.execute("UPDATE games SET match_id='7' WHERE game_id='b'")
        connection.execute("UPDATE games SET game_number=1 WHERE game_id='c'")
        assert not any(dict(connection.execute(query)).values())


def test_published_schedule_review_and_correction_sources(db):
    # 对照有修订来源的历史场次。原始异常记录仍可查，无证据的 2019 年场次保持待核。
    status = dict(db.execute("SELECT match_id, min(resolved) FROM schedule_issues GROUP BY match_id"))
    assert status["2024121604"] == status["2024121605"] == status["2020092001"] == 1
    assert status["2019040703"] == status["2019041302"] == 0
    assert db.execute("SELECT count(*) FROM schedule_issues").fetchone()[0] == db.execute(
        "SELECT count(*) FROM games WHERE length(issue_flags)>0"
    ).fetchone()[0]
    gid = "736117264_44_1734350348"
    result, bp = _game_documents(db.cursor(), gid)
    for doc in (result, bp):
        assert doc["metadata"]["match_id"] == "2024121605"
        assert doc["metadata"]["issue_flags"] == "duplicate_game_number,score_slot_count_mismatch"
        assert "https://voice.hupu.com/bbs/629489668" in doc["sources"]
    # 阵容补注的额外战报只属于赛果文档。
    gid, report = db.execute("""
        SELECT c.game_id, c.source_url FROM data_corrections c
        WHERE c.target='lineups' AND c.source_url LIKE 'https://apps.game.qq.com/%'
          AND NOT EXISTS (SELECT 1 FROM bp_evidence e WHERE e.game_id=c.game_id)
          AND NOT EXISTS (SELECT 1 FROM data_corrections x WHERE x.game_id=c.game_id AND x.target='games')
          AND EXISTS (SELECT 1 FROM bp_actions a WHERE a.game_id=c.game_id)
        LIMIT 1
    """).fetchone()
    result, bp = _game_documents(db.cursor(), gid)
    assert report in result["sources"] and report not in bp["sources"]


def test_lane_repetitions_are_per_camp_not_per_match_or_hero(tmp_path):
    # 合成样例。对手同路不算重复，同队多位队友同路也只算一次。
    path = tmp_path / "lanes.sqlite3"
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript("""
            CREATE TABLE games (game_id, league_id, league_name, series_start);
            CREATE TABLE lineups (game_id, camp, hero_id, hero_name, position_name);
            INSERT INTO games VALUES ('one','1','合成赛','2026-01-01'),('two','1','合成赛','2026-01-02');
            INSERT INTO lineups VALUES
                ('one',1,'10','甲',' 游走 '), ('one',1,'11','乙','游走'), ('one',1,'12','丙','游走'),
                ('one',2,'10','甲','游走'), ('two',1,'10','甲',' 未知 '), ('two',1,'13','丁','未知');
        """)
    rows = query_hero_lanes(hero_name="甲", database=path)
    assert rows == query_hero_lanes(hero_id="10", database=path)
    assert not query_hero_lanes(hero_name="甲", hero_id="11", database=path)
    assert [(r["position_name"], r["appearances"], r["repeated_lane_appearances"]) for r in rows] == [
        ("游走", 2, 1), (None, 1, 0),
    ]
    assert [(r["known_appearances"], r["missing_appearances"], r["share_of_known"]) for r in rows] == [
        (2, 1, 1.0), (2, 1, None),
    ]
