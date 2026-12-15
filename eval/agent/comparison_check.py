"""离线核验跨届图及缓存，输出到新目录。不调用模型或读取连接。"""

import argparse
import asyncio
import json
from contextlib import closing
from math import ceil
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import patch

from kpl_core import dataset
from bpmind.agent import comparison
from bpmind.history import comparison as history
from bpmind.schemas import ChatRequest
from bpmind.services.telemetry import route, tracing

QUESTION = ChatRequest.model_validate({
    "context": {"game": 1, "turn": 1, "team": "A", "side": "blue", "kind": "ban", "phase": "合成",
                "bestOf": 3, "globalBP": True, "gameVersion": "合成", "history": [], "legalHeroes": []},
    "messages": [{"role": "user", "content": "跨届英雄池与一抢率比较"}],
})
ARGS = {"league": "2025年夏季赛", "team": "北京 WB", "player": "梓墨"}


async def execute():
    start = perf_counter()
    with tracing() as trace:
        route("comparison")
        answer = await comparison.compare_player(QUESTION, **ARGS)
    assert answer.analyticsEvidence and trace.requests == trace.tokens == 0
    return answer, trace.export(), 1000 * (perf_counter() - start)


async def scenario(out, name, failures):
    history._rate.cache_clear()
    attempts = 0

    def lookup(snapshot, league, hero):
        nonlocal attempts
        if (league, hero) == ("20240002", "128"):
            attempts += 1
            if attempts <= failures:
                raise TimeoutError
        return history.read_rate(snapshot, league, hero)

    with patch.object(comparison, "read_rate", lookup):
        answer, trace, _ = await execute()
    partial = failures == 2
    assert trace["status"] == ("partial" if partial else "ok")
    assert attempts == (2 if failures else 1)
    assert ("曹操 · 本届减上一届" not in answer.reply) == partial
    assert sum(s["status"] == "retry" for s in trace["steps"]) == int(failures > 0)
    (out / f"{name}.json").write_text(json.dumps(trace, ensure_ascii=False, indent=2))
    return answer


async def timings(n, reply):
    durations = {"每题清空一抢缓存": [], "复用一抢缓存": []}
    for i in range(n):
        for key in list(durations)[::(-1 if i % 2 else 1)]:
            if key.startswith("每题"):
                history._rate.cache_clear()
            answer, trace, elapsed = await execute()
            assert answer.reply == reply
            cached = sum(s["status"] == "cached" for s in trace["steps"])
            assert cached == (0 if key.startswith("每题") else 6)
            durations[key].append(elapsed)
    return durations


async def verify(out):
    database = dataset.RELEASE / dataset.ASSET
    dataset.check(database)
    pool = history.player_pool(**ARGS)
    with closing(dataset.connect(database)) as db:
        heroes = [tuple(r) for r in db.execute("""
            SELECT hero_id, count(*) AS n FROM lineups JOIN games USING(game_key) JOIN matches USING(match_key)
            WHERE league_id='20250002' AND team_id='10003' AND player_name='梓墨' AND order_status='turn_ranges'
            GROUP BY hero_id ORDER BY n DESC, CAST(hero_id AS INTEGER)
        """)]
    assert heroes == [(hid, n) for hid, _, n in pool.heroes]
    assert [h for h, _ in heroes[:3]] == ["536", "140", "128"]
    out.mkdir(parents=True, exist_ok=False)
    success = await scenario(out, "success", 0)
    partial = await scenario(out, "partial", 2)
    recovered = await scenario(out, "recovered", 1)
    assert recovered.reply == success.reply
    rates = [f for f in success.analyticsEvidence.facts if "一抢率" in f.label]
    assert [(f.numerator, f.denominator) for f in rates] == [(2, 381), (0, 519), (3, 420), (0, 497), (1, 468), (3, 449)]
    n = 30
    durations = await timings(n, success.reply)
    (out / "latency.json").write_text(json.dumps(durations, ensure_ascii=False, indent=2))
    lines = ["# 跨届英雄池比较 · 离线验收", "",
             "通过固定参数直接调用跨届 LangGraph，未测自然语言路由，无模型调用。"
             "局面为合成，数据为已结束赛事，禁止在决策回放使用。", "",
             f"KPL-Dataset v{dataset.VERSION}，SHA-256 `{dataset.SHA256}`。"
             "从发布库 lineups、games、matches 按选手和战队统计普通局，逐英雄对照复盘库所有分路合计。"
             "一抢率来自复盘库 heroes 的 eligible_first_picks / available_first。"
             f"复盘库为 `{pool.snapshot.path.parent.name}`。", "",
             "## [完整成功](success.json)", "", *success.reply.splitlines(), "",
             "## [单项缺失](partial.json)", "", "注入两次超时，预算耗尽后保留其他五项已验证结果。", "",
             *partial.reply.splitlines(), "", "## [重试成功](recovered.json)", "",
             "同一项仅首次超时，重试一次后所有事实和完整成功逐字一致。", "",
             "## 查询缓存对照", "",
             "同任务预热后交替执行两种方案，一抢查询缓存按数据版本、快照文件身份、授权赛事和英雄隔离。"
             "两组均复用已编译图和系统文件缓存。P95 使用最近秩。重复计时不增加独立题量。", "",
             "| 方案 | 重复次数 | 完成次数 ↑ | 每任务一抢读库次数 ↓ | P50 毫秒 ↓ | P95 毫秒 ↓ | 模型 Token ↓ |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for key, samples in durations.items():
        p95 = sorted(samples)[ceil(n * .95) - 1]
        lines.append(f"| {key} | {n} | {n} | {6 if key.startswith('每题') else 0} | "
                     f"{median(samples):.2f} | {p95:.2f} | 0 |")
    lines += ["", "[逐次计时](latency.json)。单机短样本只能说明本次测量。", "",
              "在项目根目录执行 `uv run --offline --locked python -m eval.agent.comparison_check "
              "--output data/verification/agent-comparison-repeat`，输出目录必须不存在。", ""]
    (out / "report.md").write_text("\n".join(lines))
    print(out / "report.md")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    asyncio.run(verify(parser.parse_args().output))
