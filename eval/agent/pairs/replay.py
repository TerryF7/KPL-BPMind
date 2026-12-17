"""离线比较同一批次、同一模型的原自适应分流与当前分流。"""

import argparse

from bpmind.model.connection import PROVIDER_URLS
from bpmind.services.review_policy import prefer_combined
from .. import records
from .batch import read


def _load(run):
    with records.lock(run):
        batch = read(run)
    if not batch.complete or not {"single", "dual"} <= batch.limits.keys():
        raise ValueError("需提供单、双路均已完成的批次")
    return batch


def _summarize(rows):
    tokens = [row.tokens for row in rows]
    return (
        sum(row.full for row in rows),
        sum(row.requests for row in rows),
        sum(tokens) if None not in tokens else "未知",
    )


def replay(batch):
    endpoints = {name + "-" + records.digest(url)[:16]: url for name, url in PROVIDER_URLS.items()}
    groups = {"原自适应": [], "当前自适应": []}
    for q in batch.questions:
        key = str(q.number)
        answers = batch.results[key]
        combined = prefer_combined(q.turn, batch.model, endpoints.get(batch.provider))
        for label, use_dual in (("原自适应", q.dual), ("当前自适应", q.dual and not combined)):
            groups[label].append(answers["dual" if use_dual else "single"])
    return {name: _summarize(rows) for name, rows in groups.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    args = parser.parse_args()
    batch = _load(args.run)
    print("同一批次离线重放，不推算并发延迟或战术优劣。")
    print("| 策略 | 完整交付 ↑ | 请求 ↓ | 总 Token ↓ |\n|---|---:|---:|---:|")
    for name, (full, calls, tokens) in replay(batch).items():
        print(f"| {name} | {full}/{len(batch.questions)} | {calls} | {tokens} |")


if __name__ == "__main__":
    main()
