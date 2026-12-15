"""对照独立事实逐项评分，按任务核算尾延迟与完整度，保留改写和故障的单独分母。"""

import json
from math import ceil
from pathlib import Path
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


def check(step, row, expected, fault="", *, check_route=True):
    failures = []
    if row["failure"]:
        failures.append("咨询中止")
    if check_route and row["trace"]["route"] != step.intent:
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
    if step.intent == "local" and (not row["local"] or row["requests"]):
        failures.append("本地核对失败")
    return failures


def evaluate(data, plan, expected):
    if data["plan"] != fingerprint(plan, expected):
        raise ValueError("题面或数据变化")
    output = []
    for task, turns in zip(plan, data["rows"], strict=True):
        failures = [check(step, row, expected, task.fault) for step, row in zip(task.steps, turns, strict=True)]
        first = next((f"第{i}轮 · {reason}" for i, errors in enumerate(failures, 1) for reason in errors), "")
        route_hits = sum(step.intent == row["trace"]["route"] for step, row in zip(task.steps, turns))
        steps = [step for row in turns for step in row["trace"]["steps"]]
        bad = next((s["step"] for s in steps if s["status"] in ("timeout", "failed", "retry", "blocked")), None)
        output.append(dict(ok=not first, reason=first, error=bad, routes=route_hits, failures=failures,
                           ms=round(sum(r["ms"] for r in turns), 2), calls=sum(r["requests"] for r in turns),
                           tokens=None if any(r["tokens"] is None for r in turns) else sum(r["tokens"] for r in turns),
                           traces=[r["trace"] for r in turns]))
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
    total = sum(len(r["traces"]) for r in rows)
    return (f"{sum(r['routes'] for r in rows)}/{total} | {sum(r['ok'] for r in rows)}/{n} | "
            f"{latency[ceil(.95*n)-1]:.2f} | {mean(r['calls'] for r in rows):.2f} | "
            f"{mean(tokens) if tokens else '—'} | {len(tokens)}/{n}")


def report(output, data):
    plan, expected = tasks(), gold()
    if [x["arm"] for x in data] != list("ABC") or len({(x["protocol"], x["timeout"], x["model"]) for x in data}) != 1:
        raise ValueError("实验条件不一致")
    scores = {x["arm"]: evaluate(x, plan, expected) for x in data}
    groups = [category(t) for t in plan]
    canonical = [i for i, t in enumerate(plan) if not t.variant and not t.fault]
    observed = any("has_result" in step for group in data[0]["rows"]
                   for row in group for step in row["trace"]["steps"])
    method = ("A、B 按执行工具及回填后的独立局面请求识别意图，缺少名单仍判任务失败。"
              if observed else "A、B 以执行工具推断，")
    lines = ["# BP 咨询 · 同题配对实验", "",
             "**39 个独立任务，42 轮**。另测 4 个同题改写与 2 个故障场景，每组共 48 轮。"
             "合成第 2 手局面只作验收，赛后统计来自真实发布库，不计入年总受限回放。", "",
             "[打开离线轨迹对照](panel.html) · [基础授权](A.json) · [冻结单步](B.json) · [多步](C.json)", "",
             "A 由固定模拟模型先选数据域，域内展示全部可用只读工具。B 使用原单次查询路由。"
             "C 先确定可核验的子任务，其余走已有模型路径。A、B 均使用冻结的单步实现。"
             "三组都调用实际咨询服务与本地工具，模型传输使用相同脚本。"
             "模拟请求没有网络等待，不能据此比较真实模型能力、线上耗时或费用。", "",
             "| 范围 | 方案 | 完整意图 ↑ | 任务通过 ↑ | P95 毫秒 ↓ | 每任务请求 ↓ | 每任务 Token ↓ | 用量覆盖 ↑ |",
             "|---|---|---:|---:|---:|---:|---:|---:|"]
    for group in ["独立任务", "简单", "多轮", "混合", "跨届", "改写"]:
        ix = canonical if group == "独立任务" else [i for i,g in enumerate(groups) if g == group]
        for arm, results in scores.items():
            lines.append(f"| {group} | {arm} | {summary([results[i] for i in ix])} |")
    lines += ["", "每组预热一次候选题。每轮超时 45 秒，按任务加总所有轮次的咨询耗时，P95 取最近秩。"
              "零请求任务的 Token 为 0，模拟请求没有用量，均值只计完整观测。"
              f"完整意图按轮核查实际路由。{method}C 用请求轨迹。"
              "每项任务要求所有轮次通过，按范围、分子分母、完整名单、引用与展示逐项核对。", "",
              "## 与冻结单步版配对", "",
              "| 新方案 | 同时通过 | 新增通过 ↑ | 退步 ↓ | 同时失败 |", "|---|---:|---:|---:|---:|"]
    for arm in "AC":
        pairs = [(scores["B"][i]["ok"], scores[arm][i]["ok"]) for i in canonical]
        lines.append(f"| {arm} | {pairs.count((True,True))} | {pairs.count((False,True))} | "
                     f"{pairs.count((True,False))} | {pairs.count((False,False))} |")
    lines += ["", "## 故障恢复", "",
              "只在 C 的跨届步骤中注入超时。A、B 没有对应的依赖步骤，恢复能力未测。"
              "持续失败时检查其余五项统计、明确缺口与缺失项不展示差值，单列部分完成，不计为完整任务。", ""]
    for i, task in enumerate(plan):
        if task.fault:
            row = scores["C"][i]
            kind = "瞬时超时恢复" if task.fault == "retry" else "持续超时保留有效结果"
            lines.append(f"- {kind} {int(row['ok'])}/1，首个异常步骤 `{row['error']}`。")
    lines += ["", "## 复盘数字", "",
              "鲁班大师在 2025 年夏季赛蓝方可一抢时被选用 77/114 次。梓墨在该届普通局使用夏洛特 19 局、"
              "关羽 12 局、曹操 10 局。狂铁也是 10 局，按英雄数字 ID 升序取前三。", "",
              "## 版本", "", f"题库与标准答案摘要 `{data[0]['plan']}`。", ""]
    lines.extend(f"- {x['arm']} 后端 `{x['code']}`，提示 `{x['prompts']}`。" for x in data)
    payload = [dict(id=t.name, tag=t.variant or t.fault, group=groups[i],
                    goals=[s.intent for s in t.steps], target=t.steps[0].hero or t.steps[0].lane,
                    **{arm: values[i] for arm, values in scores.items()}) for i,t in enumerate(plan)]
    template = Path(__file__).with_name("panel.html").read_text()
    files = {"report.md":"\n".join(lines)+"\n",
             "panel.html":template.replace("__DATA__",json.dumps(payload,ensure_ascii=False).replace("<",r"\u003c"))}
    for name, content in files.items():
        path = output / name
        if path.exists() and path.read_text()!=content:
            raise ValueError("已有报告与复算结果不同，请复核数据")
        if not path.exists():
            with path.open("x", encoding="utf-8") as stream:
                stream.write(content)
    print(output / "report.md")
