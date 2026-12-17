"""在相同冻结题面上重放分流，或按角色组合两份独立双路答卷，不触发 API。"""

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
    tokens = [t for _, _, t in rows]
    return (sum(len(opinions) == 2 for opinions, _, _ in rows), sum(n for _, n, _ in rows),
            sum(tokens) if None not in tokens else "未知")


def replay(batch, opponent=None):
    if opponent and (batch.plan != opponent.plan or batch.mode != opponent.mode
                     or batch.limits["dual"] != opponent.limits["dual"]):
        raise ValueError("题面、运行模式或输出预算不一致")
    endpoints = {name + "-" + records.digest(url)[:16]: url for name, url in PROVIDER_URLS.items()}
    groups = {"原自适应": [], "当前自适应": []}
    if opponent:
        groups["异构双路"] = []
    for q in batch.questions:
        key = str(q.number)
        answers = batch.results[key]
        combined = prefer_combined(q.turn, batch.model, endpoints.get(batch.provider))
        for label, use_dual in (("原自适应", q.dual), ("当前自适应", q.dual and not combined)):
            row = answers["dual" if use_dual else "single"]
            groups[label].append((row.reviews, row.requests, row.tokens))
        if opponent:
            reviews, tokens = [], []
            for role, source in (("lineup", batch), ("opponent", opponent)):
                row = source.results[key]["dual"]
                reviews.extend(v for v in row.reviews if v.role == role)
                call = row.calls.get(role)
                tokens.append(call.tokens if call else None)
            groups["异构双路"].append((reviews, 2, sum(tokens) if None not in tokens else None))
    return {name: _summarize(rows) for name, rows in groups.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lineup")
    parser.add_argument("--opponent")
    args = parser.parse_args()
    batch = _load(args.lineup)
    other = _load(args.opponent) if args.opponent else None
    print("同题离线重放，异构双路按每题两次预留。不推算并发延迟或战术优劣。")
    print("| 策略 | 完整交付 ↑ | 请求 ↓ | 总 Token ↓ |\n|---|---:|---:|---:|")
    for name, (full, calls, tokens) in replay(batch, other).items():
        print(f"| {name} | {full}/{len(batch.questions)} | {calls} | {tokens} |")


if __name__ == "__main__":
    main()
