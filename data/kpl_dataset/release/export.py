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
    "bp_coverage", "is_peak_showdown", "issue_flags",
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
    sources = [game["game_url"], game["schedule_url"], game["peak_evidence_url"]]
    corrections = []
    if cursor.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='data_corrections'").fetchone():
        corrections = cursor.execute("""
            SELECT target, source_url, support_url FROM data_corrections
            WHERE game_id=? ORDER BY target, row_key, field
        """, (game_id,)).fetchall()

    def document_sources(table):
        urls = sources.copy()
        for target, source, support in corrections:
            if target in ("games", table):
                urls.extend((source, support))
        return list(dict.fromkeys(url for url in urls if url))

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
        "sources": document_sources("lineups"),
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
            "sources": document_sources("bp_actions"),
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
        "下表按腾讯赛事 ID 分组，首场日期取该赛事最早一场已收录系列赛的开赛日期。"
        "系列赛按 `match_id` 去重，小局按 `game_id` 去重。"
        "「有 BP 记录的小局数」包含历史录像补注及部分动作已知的小局；腾讯接口目录之外的比赛不在统计范围内。", "",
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
        "", "## 数据结构与检索口径", "",
        f"JSONL 共 **{sum(counts.values()):,} 条**，含 {counts['result']:,} 条 `result` 和 "
        f"{counts['bp']:,} 条 `bp`，两类记录通过 `metadata.game_id` 关联。"
        "`doc_id` 是稳定主键，`text` 是检索正文，`sources` 保存原始来源链接。", "",
        "文件按系列赛开赛时间（`series_start`）升序排列；同时开赛按 `match_id` 排序，"
        "同系列赛按局号（`game_number`）升序、局号相同时按 `game_id` 排序。"
        "未知开赛时间排在文件末尾，未知局号排在所属系列赛末尾。"
        "每局先写 `result`，有 BP 时紧接 `bp`；后续补收旧局可能改变行号，长期引用请认准 `doc_id`。", "",
        "做赛后复盘时可用 `result` 比较最终阵容与胜负；"
        "做赛前或逐手推荐时，输入只能使用决策当时已公开的信息，必须排除当前局的最终阵容、胜方和后续禁选动作。", "",
        "- `games` 记录赛事、赛段、系列赛、局号、当局蓝红方、胜方和时长；"
        "`lineups` 每行是一名上场英雄，记录当局阵营、英雄以及已知选手和分路。",
        "- `bp_actions` 每行是一手 Ban 或 Pick，`source_order`（从 1 开始）记录归档时的腾讯接口数组位置，重复请求的顺序可能不同。"
        "经历史录像核验的手次或区间见 `verified_order_from`、`verified_order_to` 和 `bp_evidence`"
        "（同队双选窗口内的先后可能未知）。整局 `bp` 文档包含完整后续手次，仅适合赛后复盘。",
        f"- 共标记 {peaks:,} 局巅峰对决（`is_peak_showdown = 1`），双方直接盲选阵容且允许镜像英雄。"
        "这类对局保留阵容与赛果，常规禁选为空。",
    ])
    if cursor.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='data_corrections'").fetchone():
        sections.extend([
            "- `data_corrections` 逐项记录历史核验的原值、修订值、来源和依据。"
            "`row_key` 在 `games` 中留空，在 `lineups` 中为 `阵营:英雄 ID`，在 `bp_actions` 中为 `action_id`。",
            "- 选手与分路优先保留腾讯小局详情。缺项按当局战报或转播的选手名和分路标记补录，"
            "同队的分路标签可能重复，不能据此断定实际走线。`bp_status` 和 `issue_flags` 保留原始接口状态与赛程异常，"
            "核验后的归属与局号以 `games` 为准。巅峰对决和经核实的空 Ban 位不填虚构英雄。",
        ])
    if cursor.execute("SELECT 1 FROM sqlite_schema WHERE type='view' AND name='schedule_issues'").fetchone():
        sections.append(
            "- [赛程异常视图](kpl_dataset/release/schedule_issues.sql) `schedule_issues` 只列有原始标记的小局。"
            "`resolved = 1` 表示已匹配局号或归属修订，0 表示待核。战队统计还会检查整场局序、双方队伍和胜负。"
        )
    sections.extend([
        "", "## 查询英雄分路", "",
        "用英雄 ID 或全名查询。赛事 ID 与日期可组合筛选，日期按系列赛开赛日计算，含首尾两日。"
        "例如查询 2026 年 KPL 夏季赛的墨子出场分路。", "",
        "```sh",
        "uv run --locked python -m data.kpl_dataset hero-lanes --hero-name 墨子 --league-id 20260003",
        "```", "",
        "按日期查询可使用 `--start 2026-01-01 --end 2026-12-31`。"
        "查询按上场人次计数，巅峰对决双方使用同一英雄时各计一次。"
        "结果保留所有有记录的分路，`share_of_known` 为该分路占已知分路出场的比例。"
        "`repeated_lane_appearances` 是该行出场中同局同阵营另有英雄标记为同一路的次数，已包含在 `appearances` 中。"
        "例如同队两人均标为游走时，两人的游走记录各计一次重复；对手同路不影响统计。"
        "空白或“未知”计入缺失，以 `position_name: null` 单列，`missing_appearances` 为缺失总数。"
        "找不到符合条件的出场时返回空数组。可在 SQLite 工具中直接使用"
        "[参数化 SQL](kpl_dataset/release/hero_lane_stats.sql)。",
        "", "## 查询近期 BP 关系", "",
        "此查询需要 Python 使用支持 JSON 函数的 SQLite 3.35 或更新版本。用 `--hero` 指定一位英雄的全名或 ID。以下示例查询 2026 年 KPL 夏季赛的盾山和鲁班大师，"
        "第二条命令指定第 6 手。", "",
        "```sh",
        "uv run --locked python -m data.kpl_dataset bp-relations --hero 盾山 --start 2026-08-01 "
        "--before 2026-09-30 --league-id 20260003",
        "uv run --locked python -m data.kpl_dataset bp-relations --hero 鲁班大师 --start 2026-08-01 "
        "--before 2026-09-30 --league-id 20260003 --turn 6",
        "```", "",
        "按系列赛开赛日筛选，包含 `--start`，不含必填的 `--before` 当日。`--before` 不能晚于上海当天。"
        "查询跨度为 1–60 天，省略 `--start` 时取此前 60 天。"
        "`--league-id` 支持 2026 年 KPL 春季赛（`20260001`）、夏季赛（`20260003`）和年度总决赛（`20260004`）。"
        "未指定赛事时，只取范围内最近一届适用赛事。`--turn` 可指定第 1–20 手。", "",
        "仅统计可还原的常规 BP。省略手次时，`partner` 比较有该英雄的单方阵容中搭档的出现率和全部单方阵容中的出现率。"
        "指定手次时只看对应窗口。对手已选目标后的选人记为 `response`，禁用记为 `breakup`，"
        "己方已选目标后的禁用记为 `protect`。这些名称仅区分禁选顺序和方向，不能证明教练意图、实际克制或胜率提升。"
        "比赛服版本未知。", "",
        "`hits/opportunities` 是观察组频率，`baseHits/baseOpportunities` 是对照频率，`differencePp` 为百分点差。"
        "手次统计只比较同一窗口，按此前是否已选目标分组，排除当时已不可操作的英雄。双选组合必须两人均可选，"
        "组内不推定先后。保留观察组至少 5 次机会、命中至少 3 次且涉及至少 2 支战队、"
        "对照至少 10 次机会且频率差为正的记录。结果按频率差降序，包含最近出现日期、战队和系列赛数"
        "以及最多 3 个示例小局 ID。空结果表示没有符合这些条件的记录。",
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
        "在仓库根目录运行以下命令，即可从腾讯公开赛事目录、赛程和小局详情增量拉取新完赛比赛，"
        "并同步更新 SQLite、JSONL、赛事覆盖表和上面的样例（新增比赛仅采用官方接口返回的数据）：", "",
        "```sh", "uv run --locked python -m data.kpl_dataset update", "```", "",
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
