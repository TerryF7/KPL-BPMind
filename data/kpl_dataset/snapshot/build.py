"""Build and publish one consistent offline analysis snapshot."""

import csv
import fcntl
import hashlib
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from ..sources import matches, news
from . import peak, versions

PACKAGE_DIR = Path(__file__).resolve().parents[1]
EXAMPLES_SQL = Path(__file__).resolve().with_name("examples.sql")


def export_csv(db, directory):
    directory.mkdir()
    objects = db.execute("""
        SELECT name FROM sqlite_master WHERE type IN ('table','view')
        AND name NOT GLOB 'sqlite_*' ORDER BY name
    """).fetchall()
    counts = {}
    for (name,) in objects:
        query = db.execute(f'SELECT * FROM "{name}"')
        path = directory / (name + ".csv")
        with path.open("w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow([column[0] for column in query.description])
            writer.writerows(query)
        count = db.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
        with path.open(newline="", encoding="utf-8") as file:
            reader = csv.reader(file)
            next(reader)
            if sum(1 for _ in reader) != count:
                raise ValueError(f"CSV 与 SQLite 行数不一致：{name}")
        counts[name] = count
    return counts


def verify_examples(db):
    text = EXAMPLES_SQL.read_text()
    pending, results = "", []
    for line in text.splitlines(keepends=True):
        pending += line
        if sqlite3.complete_statement(pending):
            results.append(sum(1 for _ in db.execute(pending)))
            pending = ""
    if pending.strip() or len(results) != 3:
        raise ValueError("分析示例需包含 3 条完整查询")
    return results


def write_snapshot(archive, directory):
    csv.field_size_limit(32_000_000)
    with closing(sqlite3.connect(directory / "dataset.sqlite3")) as db:
        db.execute("PRAGMA foreign_keys=ON")
        matches.build(db, archive)
        news.build(db, archive)
        peak.build(db)
        versions.build(db, archive)
        db.execute("""CREATE TABLE source_receipts (
            observation_id INTEGER PRIMARY KEY, url TEXT NOT NULL, fetched_at TEXT NOT NULL,
            sha256 TEXT, error TEXT
        )""")
        db.executemany("INSERT INTO source_receipts VALUES(?,?,?,?,?)", archive.receipts())
        db.execute("CREATE INDEX receipt_url ON source_receipts(url)")
        db.commit()
        bad_fk = db.execute("PRAGMA foreign_key_check").fetchone()
        if bad_fk or db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError(f"SQLite 完整性检查失败：{bad_fk}")
        examples = verify_examples(db)
        counts = export_csv(db, directory / "csv")
        sources = [*PACKAGE_DIR.glob("*.py"), *(PACKAGE_DIR / "sources").glob("*.py"),
                   *EXAMPLES_SQL.parent.glob("*.py"), EXAMPLES_SQL]
        source_hashes = {}
        for source in sorted(sources):
            with source.open("rb") as file:
                source_hashes[str(source.relative_to(PACKAGE_DIR.parents[1]))] = hashlib.file_digest(file, "sha256").hexdigest()
        metadata = {
            "archive_revision": archive.revision,
            "pipeline_sha256": source_hashes,
            "last_observation_utc": db.execute("SELECT max(fetched_at) FROM source_receipts").fetchone()[0],
            "row_counts": counts, "example_result_rows": examples,
            "outside_directory_game_count": None,
        }
        (directory / "manifest.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n")
        write_report(db, directory / "coverage.md", metadata)
    return metadata


def write_report(db, path, metadata):
    rows = db.execute("""
        SELECT c.league_name,c.schedule_status,c.match_count,c.total_games,c.games_with_detail,c.games_with_bp,
               c.empty_bp_arrays,c.count_complete_games,c.peak_showdown_games,c.peak_review_games,c.partial_games,v.confirmed_games,
               v.label_only_games,v.base_only_games
        FROM coverage c JOIN version_coverage v USING(league_id)
        ORDER BY c.league_id
    """)
    names = ["赛事", "赛程状态", "系列赛", "枚举小局", "已取详情", "有 BP", "空 BP 数组", "符合常规数量",
             "巅峰对决", "决胜局待核", "其他非空 BP", "精确版本", "仅游戏版本标签", "仅基础赛季"]
    lines = ["# 腾讯公开接口覆盖报告", "",
             f"原始归档序号为 {metadata['archive_revision']}，最后一次请求记录时间为 "
             f"{metadata['last_observation_utc']}。接口之外的赛事和小局总数未知。", "",
             "## 赛事覆盖", "",
             "小局按腾讯 battle_id 去重。“符合常规数量”只检查双方各选五名、各禁四或五名等字段条件。"
             "巅峰对决按双方最终阵容统计。详见 `csv/peak_showdowns.csv` 的逐局依据和镜像英雄数。", "",
             "| " + " | ".join(names) + " |",
             "| " + " | ".join("---" for _ in names) + " |"]
    for row in rows:
        lines.append("| " + " | ".join("—" if x is None else str(x).replace("|", "\\|") for x in row) + " |")
    lines.extend(["", "## 最近完赛系列赛的最后两局", ""])
    for name, end, game, peak, blue, red, picks, bans, n, url in db.execute("""
        WITH latest AS (
            SELECT match_id, league_id, end_time FROM matches
            WHERE status=2 AND in_latest_schedule=1
            ORDER BY coalesce(end_time,start_time) DESC,match_id DESC LIMIT 1
        )
        SELECT l.league_name,m.end_time,g.game_number,g.is_peak_showdown,g.blue_team_name,g.red_team_name,
               g.pick_count,g.ban_count,g.lineup_count,g.source_url
        FROM latest m JOIN games g USING(match_id) JOIN leagues l USING(league_id)
        WHERE g.in_latest_schedule=1
        ORDER BY g.game_number DESC,g.game_id DESC LIMIT 2
    """):
        mode = "（巅峰对决）" if peak == 1 else ""
        lines.append(f"- {name}（系列赛结束于 {end}），第 {game} 局{mode}。蓝方 {blue or '未知'}，"
                     f"红方 {red or '未知'}。选用 {picks if picks is not None else '未知'} 条、"
                     f"禁用 {bans if bans is not None else '未知'} 条，最终阵容记录 "
                     f"{n if n is not None else '未知'} 条。[腾讯小局接口]({url})")
    lines.extend(["", "## 英雄公告与数据质量", ""])
    first, last, count = db.execute("""
        SELECT min(published_at),max(published_at),count(*) FROM announcements
        WHERE parse_status<>'missing_detail'
    """).fetchone()
    lines.append(f"归档的候选公告详情共 {count:,} 篇，已记录的发布时间从 {first} 至 {last}。")
    heroes, notices = db.execute("""
        SELECT count(DISTINCT hero_key),count(DISTINCT announcement_id) FROM hero_changes
    """).fetchone()
    total, dated, oldest, newest = db.execute("""
        SELECT count(*),count(effective_date),min(effective_date),max(effective_date)
        FROM hero_change_history
    """).fetchone()
    lines.extend(["", f"已归属的英雄改动覆盖 {heroes} 个英雄标识、{notices} 篇公告。"
                  "同一调整可能同时出现在维护公告和专项说明中。", "",
                  f"合并可确认的重复发布后保留 {total} 条，其中 {dated} 条有更新日期"
                  f"（{oldest or '未知'} 至 {newest or '未知'}）。", "",
                  "| 腾讯公告栏目 | 可读页数 | 索引行数 | 最早发布时间 | 最晚发布时间 |",
                  "| --- | ---: | ---: | --- | --- |"])
    for tag, pages, listed, begin, end in db.execute("""
        SELECT source_tag,count(*),sum(listed_rows),min(oldest_publication),max(latest_publication)
        FROM news_index WHERE status='available' GROUP BY source_tag ORDER BY source_tag
    """):
        lines.append(f"| {tag} | {pages} | {listed} | {begin} | {end} |")
    lines.extend(["", "同一公告可在多个栏目出现。逐页条数、服务端分页终点及待核片段分别见 "
                  "`csv/news_index.csv` 和 `csv/news_review.csv`。", "",
                  "| 赛程或小局异常 | 数量 |", "| --- | ---: |"])
    for issue, count in db.execute("SELECT issue,count(*) FROM match_data_issues GROUP BY issue ORDER BY issue"):
        lines.append(f"| {issue} | {count} |")
    lines.extend(["", "## 数据表", "", "| 表或视图 | 行数 |", "| --- | ---: |"])
    for name, count in metadata["row_counts"].items():
        lines.append(f"| {name} | {count:,} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def publish(archive, output):
    output.mkdir(parents=True, exist_ok=True)
    snapshots = output / "snapshots"
    snapshots.mkdir(exist_ok=True)
    with (output / ".build.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = output / "current"
        if current.exists() and not current.is_symlink():
            raise FileExistsError(f"输出位置已有独立文件或目录：{current}")
        # Build on the final filesystem. Readers see one complete directory at a time.
        with tempfile.TemporaryDirectory(dir=snapshots) as temp:
            staged = Path(temp) / "snapshot"
            staged.mkdir()
            write_snapshot(archive, staged)
            target = snapshots / f"r{archive.revision}-{uuid4().hex[:12]}"
            staged.rename(target)
            link = Path(temp) / "new-current"
            try:
                link.symlink_to(target.relative_to(output), target_is_directory=True)
                os.replace(link, current)
            except OSError:
                target.rename(staged)
                raise
    return output / "current"
