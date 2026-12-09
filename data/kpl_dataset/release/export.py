"""从已更新的比赛库导出 RAG 记录和数据集介绍。"""

import json
import sqlite3
from collections import Counter
from pathlib import Path


SIDES = {1: "蓝方", 2: "红方"}
ACTIONS = {"ban": "禁", "pick": "选"}
METADATA_FIELDS = (
    "game_id", "match_id", "league_id", "league_name", "stage", "series_start",
    "game_number", "blue_team_id", "red_team_id", "blue_team", "red_team",
    "bp_coverage", "is_peak_showdown",
)


def _game_documents(cursor, game_id):
    """从腾讯接口记录生成文档。历史录像补注保留原有文档和来源。"""
    game = cursor.execute("SELECT * FROM games WHERE game_id = ?", (game_id,)).fetchone()
    if game is None:
        raise ValueError(f"数据库缺少小局 {game_id}")
    if cursor.execute("SELECT 1 FROM bp_evidence WHERE game_id = ? LIMIT 1", (game_id,)).fetchone():
        raise ValueError(f"小局 {game_id} 有历史核验记录，无法覆盖原文档")

    lineup = cursor.execute(
        "SELECT * FROM lineups WHERE game_id = ? ORDER BY camp, hero_id", (game_id,)
    ).fetchall()
    actions = cursor.execute(
        "SELECT * FROM bp_actions WHERE game_id = ? ORDER BY source_order", (game_id,)
    ).fetchall()
    base = {key: game[key] for key in METADATA_FIELDS if game[key] is not None}
    base["usage"] = "retrospective"
    sources = list(dict.fromkeys(url for url in (
        game["game_url"], game["schedule_url"], game["peak_evidence_url"]
    ) if url))
    header = " ".join(part for part in (
        (game["series_start"] or "")[:10], game["league_name"], game["stage"],
        f"第{game['game_number']}局" if game["game_number"] is not None else None,
        f"蓝方{game['blue_team'] or '队名未知'}，红方{game['red_team'] or '队名未知'}",
    ) if part)

    result = [header]
    if game["is_peak_showdown"] == 1:
        result.append("巅峰对决，双方盲选，允许镜像英雄。")
    elif not actions:
        result.append("接口 BP 为空，仅有最终阵容。")
    for camp, side in SIDES.items():
        entries = []
        for row in lineup:
            if row["camp"] == camp:
                details = "、".join(s for s in (row["player_name"], row["position_name"]) if s)
                entries.append(row["hero_name"] + (f"（{details}）" if details else ""))
        result.append(f"{side}最终阵容：" + "，".join(entries) + "。")
    if game["win_camp"] in SIDES:
        result.append(SIDES[game["win_camp"]] + "获胜。")
    if game["duration_ms"] is not None:
        minutes, seconds = divmod(game["duration_ms"] // 1000, 60)
        result.append(f"对局时长 {minutes} 分 {seconds} 秒。")
    yield {
        "doc_id": f"game:{game_id}:result", "kind": "result", "text": "\n".join(result),
        "metadata": {**base, "hero_ids": sorted({row["hero_id"] for row in lineup})},
        "sources": sources,
    }

    if actions:
        ordered = []
        for row in actions:
            if row["origin"] != "api" or row["source_order"] is None:
                raise ValueError(f"小局 {game_id} 包含非接口动作，无法从纯接口记录重建")
            hero = row["hero_name"] or "（英雄未知）"
            ordered.append(f"{row['source_order']} {SIDES[row['camp']]}{ACTIONS[row['action']]}{hero}")
        yield {
            "doc_id": f"game:{game_id}:bp", "kind": "bp",
            "text": header + "\n腾讯接口数组位置（实际锁定顺序仅在有录像证据时确认）：" + "；".join(ordered) + "。",
            "metadata": {**base, "hero_ids": sorted({r["hero_id"] for r in actions if r["hero_id"]}),
                         "evidence_ids": []},
            "sources": sources,
        }


def _guide(cursor, counts, sample):
    total = cursor.execute("""
        SELECT count(DISTINCT league_id), count(DISTINCT match_id), count(*),
               min(date(series_start)), max(date(series_start)), count(CASE WHEN is_peak_showdown = 1 THEN 1 END)
        FROM games
    """).fetchone()
    leagues, matches, games, first_date, last_date, peaks = total
    sections = [
        "# 王者荣耀 KPL 职业赛事数据集", "",
        f"本版收录 **{leagues:,} 项赛事、{matches:,} 场系列赛、{games:,} 局比赛**。"
        + (f"已知系列赛开赛日期从 {first_date} 到 {last_date}。" if first_date else ""),
        "",
        "下载 [SQLite 数据库](kpl-data.sqlite3) 可按表浏览或统计，"
        "[RAG 语料](kpl-data.jsonl) 每行是一条 UTF-8 JSON 记录。", "",
        "## 赛事覆盖", "",
        "表内按腾讯赛事 ID 分组，日期取该项赛事最早一场已收录系列赛的开赛日期。"
        "系列赛按 `match_id` 去重，小局按 `game_id` 去重。"
        "BP 局数包含历史录像补注和部分动作已知的小局。接口目录之外的比赛总数未知。", "",
        "| 腾讯目录赛事名 | 首场日期 | 系列赛数 | 小局数 | 有 BP 记录的小局数 |",
        "|---|---|---:|---:|---:|",
    ]
    leagues_table = cursor.execute("""
        SELECT league_id, max(league_name), min(date(series_start)), count(DISTINCT match_id),
               count(*), sum(EXISTS(SELECT 1 FROM bp_actions a WHERE a.game_id = g.game_id))
        FROM games g GROUP BY league_id ORDER BY min(series_start), league_id
    """)
    for _, name, start, series, num, bp_games in leagues_table:
        label = name.replace("|", "\\|").replace("\n", " ")
        sections.append(f"| {label} | {start or '未知'} | {series:,} | {num:,} | {bp_games:,} |")
    sections.extend([
        "", "## 数据与检索", "",
        f"JSONL 共 **{sum(counts.values()):,} 条**，其中 `result` 有 {counts['result']:,} 条，"
        f"`bp` 有 {counts['bp']:,} 条。两类文档通过 `metadata.game_id` 关联。"
        "`doc_id` 是稳定标识，`text` 是检索正文，`sources` 保存原始来源链接。", "",
        "JSONL 按腾讯赛程的系列赛开赛时间（`series_start`）从早到晚排列。同时开赛的系列赛按 `match_id` 排序，"
        "同一系列赛按局号（`game_number`）升序排列，局号相同时按 `game_id` 排序。"
        "未知开赛时间排在文件末尾，未知局号排在所属系列赛末尾。"
        "每局先写 `result`，有 BP 时紧接一条 `bp`。补收旧局会改变后续行号，可用 `doc_id` 持久引用记录。", "",
        "已完赛小局的 `result` 可用于比较双方最终阵容与胜负。"
        "做赛前或逐手推荐时，输入仅限决策当时已公开的信息，须排除当前局的最终阵容、胜方和后续禁选动作。", "",
        "- `games` 记录赛事、赛段、系列赛、局号、当局蓝红方、胜方和时长。"
        "`lineups` 每行是一名上场英雄，保存当局阵营、英雄及已知的选手和分路。",
        "- `bp_actions` 每行是一手 Ban 或 Pick。`source_order` 从 1 开始，沿用腾讯数组顺序。"
        "历史核验的手次或区间另见 `verified_order_from`、`verified_order_to` 和 `bp_evidence`。"
        "双选区间内部的先后可能未知。逐局 BP 文档包含后续手次，适用于赛后复盘。",
        f"- 已标记 {peaks:,} 局巅峰对决。`is_peak_showdown = 1` 表示双方直接选择阵容，允许镜像英雄。"
        "这类比赛保留阵容与赛果，常规禁选过程为空。",
        "", "## 最近一局常规禁选样例", "",
    ])
    if sample:
        for kind, heading in (("bp", "BP 记录"), ("result", "最终阵容与赛果记录")):
            number, doc = sample[kind]
            sections.extend([
                f"### {heading}", "",
                f"`kind = {kind}` · `doc_id = {doc['doc_id']}` · JSONL 第 {number} 行", "",
                "> " + "\\\n> ".join(doc["text"].splitlines()), "",
            ])
    else:
        sections.extend(["本版尚无开赛时间已知且有常规 BP 记录的小局。", ""])
    sections.extend([
        "## 更新比赛", "",
        "在仓库根目录运行以下命令。脚本从腾讯公开赛事目录、赛程和小局详情获取最新比赛，"
        "同步更新 SQLite、JSONL、赛事覆盖表和上面的样例。新比赛仅使用官方接口返回的内容。", "",
        "```sh", "python -m data.kpl_dataset update", "```", "",
    ])
    return "\n".join(sections)


def write_release_exports(db: sqlite3.Connection, previous_corpus: Path, corpus_out: Path,
                          guide_out: Path, changed_game_ids: set[str]) -> None:
    """写入暂存目录，保留历史比赛文档原文，同时移除旧版英雄公告。"""
    if len({path.resolve() for path in (previous_corpus, corpus_out, guide_out)}) != 3:
        raise ValueError("原始语料和两个暂存文件必须使用不同路径")
    cur = db.cursor()
    cur.row_factory = sqlite3.Row
    rows = {}
    with previous_corpus.open("rb") as previous:
        for raw in previous:
            doc = json.loads(raw)
            kind, doc_id = doc["kind"], doc["doc_id"]
            if kind == "hero_change":
                continue
            if kind not in {"bp", "result"} or doc_id in rows:
                raise ValueError(f"语料中存在重复文档或未知记录类型 {doc_id}")
            if doc_id != f"game:{doc['metadata']['game_id']}:{kind}":
                raise ValueError(f"文档 ID 与小局不符：{doc_id}")
            rows[doc_id] = raw

    for gid in changed_game_ids:
        rows.pop(f"game:{gid}:bp", None)
        for doc in _game_documents(cur, gid):
            rows[doc["doc_id"]] = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"

    latest = cur.execute("""
        SELECT g.game_id FROM games g
        WHERE julianday(series_start) IS NOT NULL AND coalesce(is_peak_showdown, 0) = 0
          AND EXISTS (SELECT 1 FROM bp_actions a WHERE a.game_id = g.game_id AND a.origin = 'api')
        ORDER BY julianday(series_start) DESC, match_id DESC, game_number DESC, game_id DESC LIMIT 1
    """).fetchone()
    sample_id = latest[0] if latest else None
    games = cur.execute("""
        SELECT game_id, julianday(series_start) AS start_time,
               EXISTS (SELECT 1 FROM bp_actions a WHERE a.game_id = g.game_id) AS has_bp
        FROM games g
        ORDER BY start_time IS NULL, start_time, match_id, game_number IS NULL, game_number, game_id
    """)
    sample = {}
    counts = Counter()
    with corpus_out.open("wb") as output:
        for gid, _, has_bp in games:
            for kind in (("result", "bp") if has_bp else ("result",)):
                doc_id = f"game:{gid}:{kind}"
                if doc_id not in rows:
                    raise ValueError(f"语料缺少比赛记录 {doc_id}")
                raw = rows.pop(doc_id)
                output.write(raw if raw.endswith(b"\n") else raw + b"\n")
                counts[kind] += 1
                if gid == sample_id:
                    sample[kind] = (sum(counts.values()), json.loads(raw))
    if rows:
        raise ValueError(f"语料中有 {len(rows)} 条记录无法与数据库匹配，例如 {min(rows)}")
    guide_out.write_text(_guide(cur, counts, sample), encoding="utf-8")
