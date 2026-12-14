"""从核验版 SQLite 只读导出赛后检索用的赛果和 BP 记录。"""

import argparse
import json
import os
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "backend"))

from kpl_core.dataset import check, digest, resolve_database

OUTPUT = ROOT / "data/exports/kpl-bpmind.jsonl"
SIDES = {1: "蓝方", 2: "红方"}
ACTIONS = {"ban": "禁", "pick": "选"}
METADATA_FIELDS = (
    "game_key", "match_key", "game_id", "match_id", "league_id", "league_name", "stage", "series_start",
    "game_number", "blue_team_id", "red_team_id", "blue_team", "red_team",
    "bp_status", "order_status", "is_peak_showdown",
)


def result_document(db, game, header, base, sources, has_bp):
    lineup = db.execute(
        "SELECT * FROM lineups WHERE game_key=? ORDER BY camp, hero_id", (game["game_key"],)
    ).fetchall()
    lines = [header]
    if game["is_peak_showdown"] == 1:
        lines.append("巅峰对决，双方盲选，允许镜像英雄。")
    elif not has_bp:
        lines.append("接口 BP 为空，仅有最终阵容。")
    for camp, side in SIDES.items():
        heroes = []
        for row in lineup:
            if row["camp"] == camp:
                details = "、".join(s for s in (row["player_name"], row["position_name"]) if s)
                heroes.append(row["hero_name"] + (f"（{details}）" if details else ""))
        lines.append(f"{side}最终阵容：" + "，".join(heroes) + "。")
    if game["win_camp"] in SIDES:
        lines.append(SIDES[game["win_camp"]] + "获胜。")
    if game["duration_ms"] is not None:
        minutes, seconds = divmod(game["duration_ms"] // 1000, 60)
        lines.append(f"对局时长 {minutes} 分 {seconds} 秒。")

    metadata = {**base, "hero_ids": sorted({row["hero_id"] for row in lineup})}
    return {
        "doc_id": f"game:{game['game_id'] or game['game_key']}:result", "kind": "result", "text": "\n".join(lines),
        "metadata": metadata, "sources": sources,
    }


def bp_document(db, game, header, base, sources):
    """仅按已核验的轮次和手次范围排列，双选和未还原顺序的记录按名称列举。"""
    gid = game["game_id"] or game["game_key"]
    actions = db.execute("""
        SELECT camp, action, hero_id, hero_name, turn_number, order_min, order_max
        FROM bp_actions WHERE game_key=?
    """, (game["game_key"],)).fetchall()
    if not actions:
        return None
    windows = {}
    for row in actions:
        if row["action"] == "ban" and row["hero_id"] is None:
            label = SIDES[row["camp"]] + "空 Ban"
        else:
            label = SIDES[row["camp"]] + ACTIONS[row["action"]] + row["hero_name"]
        window = row["turn_number"], row["order_min"], row["order_max"]
        windows.setdefault(window, []).append(label)

    lines = [header]
    for (turn, low, high), items in sorted(windows.items()):
        if game["is_peak_showdown"]:
            title = "巅峰对决，双方盲选"
        elif game["order_status"] == "not_observed":
            title = "禁选顺序未知"
        else:
            span = f"第{low}手" if low == high else f"第{low}–{high}手，内部先后未知"
            title = f"第{turn}轮（{span}）"
        lines.append(title + "：" + "、".join(sorted(items)) + "。")
    return {
        "doc_id": f"game:{gid}:bp", "kind": "bp", "text": "\n".join(lines),
        "metadata": {**base, "hero_ids": sorted({r["hero_id"] for r in actions if r["hero_id"]})},
        "sources": sources,
    }


def documents(db):
    """按开赛时间和局号排列。同局先给赛果，有禁选动作时再给 BP。"""
    for game in db.execute("""
        SELECT g.game_key, g.match_key, g.game_id, m.match_id, m.league_id, l.league_name, m.stage_name AS stage,
               m.start_time AS series_start, julianday(m.start_time) AS started,
               g.game_number, g.blue_team_id, g.red_team_id,
               g.blue_team_name AS blue_team, g.red_team_name AS red_team,
               g.win_camp, g.duration_ms, g.bp_status, g.order_status,
               g.order_status='blind_pick' AS is_peak_showdown,
               g.source_url AS game_url, m.source_url AS schedule_url
        FROM games AS g JOIN matches AS m USING (match_key) JOIN leagues AS l USING (league_id)
        ORDER BY started IS NULL, started, match_key, game_number IS NULL, game_number, game_key
    """):
        header = " ".join(part for part in (
            (game["series_start"] or "")[:10], game["league_name"], game["stage"],
            f"第{game['game_number']}局" if game["game_number"] is not None else None,
            f"蓝方{game['blue_team'] or '队名未知'}，红方{game['red_team'] or '队名未知'}",
        ) if part)
        base = {key: game[key] for key in METADATA_FIELDS if game[key] is not None}
        base["usage"] = "retrospective"
        sources = [game["game_url"], game["schedule_url"]]
        bp = bp_document(db, game, header, base, sources)
        yield result_document(db, game, header, base, sources, bp is not None)
        if bp:
            yield bp


def export(database, output):
    if database is None:
        database = resolve_database()
    else:
        check(database)
    if output.suffix != ".jsonl" or output.is_symlink():
        raise ValueError("输出路径须为普通 .jsonl 文件。")
    output.parent.mkdir(parents=True, exist_ok=True)
    counts = Counter()
    with TemporaryDirectory(dir=output.parent) as temp:
        staged = Path(temp) / "export.jsonl"
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            with staged.open("w", encoding="utf-8", newline="\n") as stream:
                for doc in documents(db):
                    stream.write(json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n")
                    counts[doc["kind"]] += 1
        # 完成写入后才公开结果。重复导出相同内容时保留原文件。
        try:
            os.link(staged, output)
        except FileExistsError:
            if not output.is_file() or digest(output) != digest(staged):
                raise ValueError("目标已有其他内容，请用 --output 指定新文件。") from None
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, help="只读校验并使用指定文件，不联网")
    parser.add_argument("--output", type=Path, default=OUTPUT, help="输出路径，默认 data/exports/kpl-bpmind.jsonl")
    args = parser.parse_args()
    try:
        counts = export(args.database, args.output)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.error(str(error))
    print(f"{args.output} 共 {sum(counts.values()):,} 条，赛果 {counts['result']:,} 条，BP {counts['bp']:,} 条。")


if __name__ == "__main__":
    main()
