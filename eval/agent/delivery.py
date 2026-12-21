"""整题时效。失败保留在分母内，未计时的任务不估算延迟。"""

import json

from .metrics.efficiency import percentile

DEADLINE_MS = 5000


def summary(results):
    """每行是一道题的 (是否完整通过, 整题毫秒数)，包括部分交付和中断。"""
    results = list(results)
    times = [ms for _, ms in results if ms is not None]
    passed = sum(ok for ok, _ in results)
    on_time = sum(ok and ms is not None and ms <= DEADLINE_MS for ok, ms in results)
    return {
        "n": len(results), "passed": passed, "on_time": on_time, "timed": len(times),
        "on_time_rate": on_time / len(results) if results else None,
        **{f"p{p}_ms": percentile(times, p / 100) if times else None for p in (50, 90, 95)},
        "max_ms": max(times, default=None),
    }


def files(groups, *, mode, note):
    """另存时效报告，原报告仍可按字节复核。"""
    lines = ["# 限时交付", "", note, "",
             "限时交付要求整题通过且耗时不超过 5 秒。失败、中断和计时缺失均未达标。"
             "延迟按全部已计时样本取最近秩，包含失败，单位为毫秒。", ""]
    if mode == "mock":
        lines += ["模拟传输仅用于检查流程，耗时不能代表线上模型。", ""]
    lines += ["| 范围 | 通过 ↑ | 5 秒内通过 ↑ | 计时覆盖 ↑ | P50 ↓ | P90 ↓ | P95 ↓ | 最大值 ↓ |",
              "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for name, row in groups.items():
        n = row["n"]
        rate = f'{row["on_time"]}/{n}（{row["on_time_rate"]:.1%}）' if n else "—"
        times = " | ".join(str(row[k]) if row[k] is not None else "—"
                           for k in ("p50_ms", "p90_ms", "p95_ms", "max_ms"))
        lines.append(f'| {name} | {row["passed"]}/{n} | {rate} | {row["timed"]}/{n} | {times} |')
    data = {"mode": mode, "deadline_ms": DEADLINE_MS, "groups": groups}
    return {"delivery.md": "\n".join(lines) + "\n",
            "delivery.json": json.dumps(data, ensure_ascii=False, indent=2) + "\n"}
