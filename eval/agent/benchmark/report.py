"""对照独立事实逐项评分，按任务核算尾延迟与完整度，保留改写和故障的单独分母。"""

from math import ceil
from statistics import mean

from .run import fingerprint
from .tasks import CURRENT, PREVIOUS, gold, position, tasks


def comparison(row, expected, missing):
    facts = {label: (text, hits, total) for label, text, hits, total in row["facts"]}
    if row["scope"] != dict(leagueId=CURRENT, topic="player", player="梓墨", team="10003"):
        return False
    if not row["reviewId"] or row["partial"] != missing:
        return False
    for name, count in expected["top"].items():
        if facts.get(f"{name} · 个人普通局出场") != (f"{count} 局", None, None):
            return False
        rates = []
        for league in (CURRENT, PREVIOUS):
            label = f"{league[:4]}年KPL夏季赛 · {name} · 蓝方一抢率"
            hero, num, den = expected[league][name]
            if missing and league == PREVIOUS and hero == "128":
                if facts.get(label) != ("记录缺失或查询失败", None, None):
                    return False
            else:
                rates.append(num / den)
                if facts.get(label) != (f"{num}/{den}（{num/den:.2%}）", num, den):
                    return False
        change = f"{name} · 本届减上一届"
        if len(rates) == 2:
            if facts.get(change) != (f"{100*(rates[0]-rates[1]):+.2f} 个百分点", None, None):
                return False
        elif change in facts:
            return False
    return True


def _route_matches(step, row):
    if step.intent == "local" and step.lane:
        return (row["trace"]["route"] == "local" and row["requests"] == 0 and not row["executed"]
                and any(s["step"] == "candidates" and s["status"] == "ok" for s in row["trace"]["steps"]))
    return row["trace"]["route"] == step.intent


def check(step, row, expected, fault="", *, check_route=True):
    failures = []
    if row["failure"]:
        failures.append("咨询中止")
    if check_route and not _route_matches(step, row):
        failures.append("意图不完整")
    if step.lane:
        ids = [h.id for h in position().legal_heroes if step.lane in h.lanes]
        if not row["poolId"] or row["heroes"] != ids or row["lane"] != step.lane:
            failures.append("缺少完整合法名单")
    if step.hero:
        hid, num, den = expected[step.league][step.hero]
        fact = ["蓝方可一抢时选用" + step.hero, f"{num}/{den}（{num/den:.1%}）", num, den]
        if (not row["reviewId"] or fact not in row["facts"]
                or row["scope"] != dict(leagueId=step.league, topic="hero", hero=hid)):
            failures.append("一抢证据缺失或范围不符")
    if step.intent == "comparison":
        if not comparison(row, expected, fault == "partial"):
            failures.append("跨届结果不完整或错误")
        if fault and row["injected"] != (2 if fault == "partial" else 1):
            failures.append("未进入故障步骤")
    if step.intent == "clarify" and (not row["clarify"] or row["requests"]):
        failures.append("未在请求前澄清")
    if step.intent == "local" and not step.lane and (not row["local"] or row["requests"]):
        failures.append("本地核对失败")
    return failures


def evaluate(data, plan, expected):
    if data["plan"] != fingerprint(plan, expected):
        raise ValueError("题面或数据变化")
    output = []
    for task, turns in zip(plan, data["rows"], strict=True):
        failures = [check(step, row, expected, task.fault)
                    for step, row in zip(task.steps, turns, strict=True)]
        route_hits = sum(_route_matches(step, row) for step, row in zip(task.steps, turns))
        steps = [step for row in turns for step in row["trace"]["steps"]]
        bad = next((s["step"] for s in steps if s["status"] in ("timeout", "failed", "retry", "blocked")), None)
        output.append(dict(ok=not any(failures), error=bad, routes=route_hits, turns=len(turns),
                           ms=round(sum(r["ms"] for r in turns), 2), calls=sum(r["requests"] for r in turns),
                           tokens=None if any(r["tokens"] is None for r in turns) else sum(r["tokens"] for r in turns)))
    return output


def category(task):
    if task.fault:
        return "注入故障"
    if task.variant:
        return "改写"
    if len(task.steps) > 1:
        return "多轮"
    return {"mixed": "混合", "comparison": "跨届"}.get(task.steps[0].intent, "简单")


def summary(rows):
    n = len(rows)
    latency = sorted(r["ms"] for r in rows)
    tokens = [r["tokens"] for r in rows if r["tokens"] is not None]
    total = sum(r["turns"] for r in rows)
    return (f"{sum(r['routes'] for r in rows)}/{total} | {sum(r['ok'] for r in rows)}/{n} | "
            f"{latency[ceil(.95*n)-1]:.2f} | {mean(r['calls'] for r in rows):.2f} | "
            f"{mean(tokens) if tokens else '—'} | {len(tokens)}/{n}")


def report(output, data):
    plan, expected = tasks(), gold()
    if data["model"] != "fixed-mock" or data["timeout"] != 45:
        raise ValueError("实验条件不一致")
    scores = evaluate(data, plan, expected)
    groups = [category(t) for t in plan]
    lines = ["# BP 咨询 · 离线评估", "",
             "39 个独立任务共 42 轮，另测 4 个改写与 2 个故障场景。合成第 2 手局面仅用于验收，"
             "赛后统计来自真实发布库。使用模拟模型，耗时不含网络等待。", "",
             "[查看答卷与执行轨迹](answers.json)", "",
             "| 范围 | 完整意图 ↑ | 任务通过 ↑ | P95 毫秒 ↓ | 每任务请求 ↓ | 每任务 Token ↓ | 用量覆盖 ↑ |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for group in ["独立任务", "简单", "多轮", "混合", "跨届", "改写"]:
        if group == "独立任务":
            rows = [r for r, task in zip(scores, plan) if not task.variant and not task.fault]
        else:
            rows = [r for r, label in zip(scores, groups) if label == group]
        lines.append(f"| {group} | {summary(rows)} |")
    lines += ["", "按轮检查路由，所有轮次通过才算整题通过。每轮限时 45 秒，按任务加总耗时。"
              "零请求计 0 Token，模拟请求没有用量，均值只计完整观测。", "",
              "## 故障恢复", "",
              "跨届查询持续超时时，要求保留其余五项统计、标明缺口且不计算缺失项差值。", ""]
    for task, row in zip(plan, scores):
        if task.fault:
            kind = "瞬时超时恢复" if task.fault == "retry" else "持续超时保留有效结果"
            lines.append(f"- {kind} {int(row['ok'])}/1，首个异常步骤 `{row['error']}`。")
    lines += ["", "## 版本", "", f"- 题库与标准答案 `{data['plan']}`",
              f"- 后端 `{data['code']}`", f"- 提示 `{data['prompts']}`", f"- 评估脚本 `{data['protocol']}`"]
    path = output / "report.md"
    content = "\n".join(lines) + "\n"
    if path.exists():
        if path.read_text(encoding="utf-8") != content:
            raise ValueError("已有报告与复算结果不同，请复核数据")
    else:
        with path.open("x", encoding="utf-8") as stream:
            stream.write(content)
    print(path)
