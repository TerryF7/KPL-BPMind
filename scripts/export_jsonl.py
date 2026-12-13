"""从核验版 SQLite 只读导出赛后检索用的赛果和 BP 记录。"""

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .check_kpl import DATABASE, check, digest
else:
    from check_kpl import DATABASE, check, digest

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data/exports/kpl-bpmind.jsonl"
SIDES = {1: "蓝方", 2: "红方"}
ACTIONS = {"ban": "禁", "pick": "选"}
METADATA_FIELDS = (
    "game_id", "match_id", "league_id", "league_name", "stage", "series_start",
    "game_number", "blue_team_id", "red_team_id", "blue_team", "red_team",
    "bp_coverage", "is_peak_showdown", "issue_flags",
)


def result_document(db, game, header, base, sources, has_bp):
    lineup = db.execute(
        "SELECT * FROM lineups WHERE game_id=? ORDER BY camp, hero_id", (game["game_id"],)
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
    if game["league_id"][:4] in ("2019", "2020"):
        metadata["lane_source"] = "api"
    else:
        reviews = db.execute(
            "SELECT camp, hero_id FROM lane_reviews WHERE game_id=? ORDER BY camp, hero_id", (game["game_id"],)
        )
        keys = [f"{camp}:{hero}" for camp, hero in reviews]
        if keys:
            metadata["lane_review_keys"] = keys
    return {
        "doc_id": f"game:{game['game_id']}:result", "kind": "result", "text": "\n".join(lines),
        "metadata": metadata, "sources": sources,
    }


def _verified_action(label, action, proof):
    """完整录像补录按整局列出处，单手补注另标对应战报和阵容。"""
    if action["origin"] == "video_empty_array":
        return label
    reports = {"official_match_report": "官方战报", "media_match_report": "媒体战报"}
    refs = []
    if proof["report_type"] in reports:
        refs.append(reports[proof["report_type"]])
    if proof["lineup_url"]:
        refs.append("腾讯最终阵容")
    return label + ("（另见" + "、".join(refs) + "）" if refs else "")


def _ban_note(note, proof):
    finding = {"empty_ban_slot": "有空 Ban 位", "ban_rights_revoked": "失去 Ban 资格"}
    line = SIDES[note["camp"]] + finding[note["finding"]] + f"，涉及 {note['affected_slots']} 个禁用位"
    if note["reason"]:
        return line + "，" + note["reason"]
    if proof["report_type"] == "official_match_report" and "放弃" in (proof["report_section"] or ""):
        return line + "。腾讯战报记为“放弃”，未说明原因。"
    return line + "。"


def bp_document(db, game, header, base, sources):
    """分别列出接口位置、录像时间窗和已证实的相对先后，不推测实际锁定顺序。"""
    gid = game["game_id"]
    actions = db.execute(
        "SELECT * FROM bp_actions WHERE game_id=? ORDER BY source_order, action_id", (gid,)
    ).fetchall()
    if not actions:
        return None
    evidence = {r["evidence_id"]: r for r in db.execute(
        "SELECT * FROM bp_evidence WHERE game_id=? ORDER BY evidence_id", (gid,)
    )}
    labels, windows, original = {}, {}, []
    for row in actions:
        label = SIDES[row["camp"]] + ACTIONS[row["action"]] + (row["hero_name"] or "（英雄未知）")
        labels[row["action_id"]] = label
        if row["origin"] in ("api", "api_verified_window"):
            original.append(f"{row['source_order']} {label}")
        if row["verified_order_from"] is not None:
            window = row["verified_order_from"], row["verified_order_to"]
            verified = _verified_action(label, row, evidence[row["evidence_id"]])
            windows.setdefault(window, []).append(verified)

    lines = [header]
    if original:
        lines.append("腾讯接口数组位置（实际锁定顺序仅在有录像证据时确认）：" + "；".join(original) + "。")
    for (low, high), items in sorted(windows.items()):
        span = f"{low}手" if low == high else f"{low}–{high}手区间（内部先后未知）"
        lines.append(f"录像第{span}：" + "、".join(sorted(items)) + "。")
    for earlier, later in db.execute("""
        SELECT earlier_action_id, later_action_id FROM bp_precedence
        WHERE game_id=? ORDER BY earlier_action_id, later_action_id
    """, (gid,)):
        lines.append(f"录像确认先后：{labels[earlier]}先于{labels[later]}。")
    for note in db.execute("SELECT * FROM bp_notes WHERE game_id=? ORDER BY note_id", (gid,)):
        lines.append(_ban_note(note, evidence[note["evidence_id"]]))

    urls = list(sources)
    for proof in evidence.values():
        for field in ("video_url", "final_video_url", "lineup_url", "support_url", "report_url"):
            if proof[field]:
                urls.append(proof[field])
    return {
        "doc_id": f"game:{gid}:bp", "kind": "bp", "text": "\n".join(lines),
        "metadata": {**base, "hero_ids": sorted({r["hero_id"] for r in actions if r["hero_id"]}),
                     "evidence_ids": list(evidence)},
        "sources": list(dict.fromkeys(urls)),
    }


def documents(db):
    """按开赛时间和局号排列。同局先给赛果，有禁选动作时再给 BP。"""
    for game in db.execute("""
        SELECT *, julianday(series_start) AS started FROM games
        ORDER BY started IS NULL, started, match_id, game_number IS NULL, game_number, game_id
    """):
        header = " ".join(part for part in (
            (game["series_start"] or "")[:10], game["league_name"], game["stage"],
            f"第{game['game_number']}局" if game["game_number"] is not None else None,
            f"蓝方{game['blue_team'] or '队名未知'}，红方{game['red_team'] or '队名未知'}",
        ) if part)
        base = {key: game[key] for key in METADATA_FIELDS if game[key] is not None}
        base["usage"] = "retrospective"
        corrections = db.execute("""
            SELECT target, source_url, support_url FROM data_corrections
            WHERE game_id=? ORDER BY target, row_key, field
        """, (game["game_id"],)).fetchall()

        def sources(table):
            urls = [game["game_url"], game["schedule_url"], game["peak_evidence_url"]]
            for target, source, support in corrections:
                if target in ("games", table):
                    urls.extend((source, support))
            return list(dict.fromkeys(url for url in urls if url))

        bp = bp_document(db, game, header, base, sources("bp_actions"))
        yield result_document(db, game, header, base, sources("lineups"), bp is not None)
        if bp:
            yield bp


def export(database, output):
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
            output.hardlink_to(staged)
        except FileExistsError:
            if not output.is_file() or digest(output) != digest(staged):
                raise ValueError("目标已有其他内容，请用 --output 指定新文件。") from None
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATABASE, help="项目清单指定的 SQLite")
    parser.add_argument("--output", type=Path, default=OUTPUT, help="输出路径，默认 data/exports/kpl-bpmind.jsonl")
    args = parser.parse_args()
    try:
        counts = export(args.database, args.output)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.error(str(error))
    print(f"{args.output} 共 {counts.total():,} 条，赛果 {counts['result']:,} 条，BP {counts['bp']:,} 条。")


if __name__ == "__main__":
    main()
