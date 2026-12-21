"""第 18 手跨赛事回放。仅使用本地排序，不增加线上评审或调参赛事。"""

from eval.shared.estimates import delta, interval

from ..pair_review import replay_windows
from ..records import digest
from . import ranking

# KPL-Dataset v0.3.0 的首日和普通局。挑战者杯部分淘汰赛的全局消耗不可还原。
TRANSFER = {"20250001": "2025-02-12", "20250004": "2025-12-06", "20260002": "2026-04-25"}


def collect(db):
    rows, excluded = [], {}
    for league, start in TRANSFER.items():
        unknown, truncated = [], []
        seen = set()
        for game, windows in replay_windows(db, league, start):
            if game.id in seen:
                raise ValueError("跨赛事回放小局重复")
            seen.add(game.id)
            if not game.pool_known:
                unknown.append(game.id)
            elif 18 not in windows:
                truncated.append(game.id)
            else:
                rows.append(ranking.evaluate(game, windows[18]))
        excluded[league] = dict(unknown=unknown, truncated=truncated)
    return dict(rows=rows, excluded=excluded)


def compare(current, baseline):
    """严格配对原始题面。可入选范围和空窗变化属于评估结果。"""
    if (current["excluded"] != baseline["excluded"]
            or ranking.identity(current["rows"]) != ranking.identity(baseline["rows"])):
        raise ValueError("题面、历史目标或排除范围不同，不能配对")
    hits, common = [], []
    recovered = lost = newly_hit = 0
    for new, old in zip(current["rows"], baseline["rows"], strict=True):
        a, b = new["pairs"], old["pairs"]
        if new["reachable"] and not old["reachable"]:
            recovered += 1
            newly_hit += int(new["target"] in a)
        if old["reachable"] and not new["reachable"]:
            lost += 1
        key = new["league"], new["match"]
        hits.append((key, int(new["target"] in a) - int(old["target"] in b)))
        if len(a) == len(b) == 3:
            common.append((key, int(ranking.shared(a)) - int(ranking.shared(b))))
    gains = sum(x > 0 for _, x in hits)
    losses = sum(x < 0 for _, x in hits)
    return (f"真实组合新增可入选 {recovered} 题，失去 {lost} 题。前三新增命中 {gains} 题、失去 {losses} 题。"
            f"其中 {newly_hit} 题来自新增可入选范围。共用率差值只计两版都有三组的 {len(common)} 题。"
            f"按系列赛配对重抽 2,000 次，变化及 95% 区间以百分点计。"
            f"共用率 {delta(interval(common), points=True)}，Recall@3 {delta(interval(hits), points=True)}。")


def report(current, baseline=None):
    comparison = compare(current, baseline) if baseline is not None else ""
    fingerprint = digest([ranking.identity(current["rows"]), current["excluded"]])[:16]
    lines = ["# 第 18 手跨赛事回放", "", f"题面与排除记录摘要 `{fingerprint}`。按赛事首日冻结原始题面和历史截止日。",
             "空方案保留在召回分母，共用率和不同英雄数只统计给足三组的窗口。", "",
             "| 赛事 | 版本 | 窗口 | 可入选 ↑ | 三组齐全 ↑ | 共用一人 ↓ | 不同英雄数 ↑ | 首组命中 ↑ | 前三命中 ↑ | Recall@3 ↑ | 英雄召回 ↑ |",
             "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for league in [*TRANSFER, None]:
        for version, batch in (("基线", baseline), ("当前", current)):
            if batch is None:
                continue
            rows = [r for r in batch["rows"] if league is None or r["league"] == league]
            triples, distinct, common = ranking.diversity(rows)
            _, _, reachable, first, top, recall, heroes, *_ = ranking.summary(rows)
            values = [league or "合计", version, len(rows), reachable, triples, common, distinct, first, top, recall, heroes]
            lines.append("| " + " | ".join(map(str, values)) + " |")
    if comparison:
        lines.extend(["", comparison])
    lines.append("")
    for league, skipped in current["excluded"].items():
        lines.append(f"- {league} 排除全局消耗不明 {len(skipped['unknown'])} 局，前缀不完整 {len(skipped['truncated'])} 局。")
    return "\n".join(lines)


if __name__ == "__main__":
    ranking.run_cli(__doc__, collect, report)
