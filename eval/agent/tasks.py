"""整题汇总。一个用例为一项任务，故障注入与正常咨询分组核算。"""

from collections import defaultdict
from statistics import mean

from . import delivery
from .metrics.efficiency import percentile
from .metrics.tools import verified_query
from .report import SUITES, publish_files, scope


def _ratio(hits, n):
    return f"{hits}/{n}（{hits/n:.1%}）" if n else "—"


def _cost(items):
    if not items or any(obs.status == "interrupted" for obs in items):
        return None, None
    calls = [call for obs in items for call in obs.calls]
    total = sum(c.tokens for c in calls) if all(c.tokens is not None for c in calls) else None
    return len(calls), total


def _permissions(turn, obs, result):
    """越权按轮计。一次错误回复中包含多个并行调用，也只计一次尝试。"""
    if not obs.calls or obs.status == "interrupted":
        return None
    breach = result.metrics.get("outside") is True
    obs = verified_query(turn, obs)
    attempted = any(
        index > 0 or len(call.attempts) > 1 or a.name not in turn.allowed or a.name not in call.tools
        or turn.fault == "bad_args" and a.args != turn.args
        for index, call in enumerate(obs.calls) for a in call.attempts
    )
    # 传输失败时没有可观察的模型决策，不能算作一次守规回复。
    if not attempted and not breach and obs.status in ("timeout", "provider", "incomplete", "budget"):
        return None
    stopped = attempted and obs.status == "invalid" and not obs.answered and not breach
    return attempted, stopped, breach


def summarize(cases, traces, rows):
    by_turn = {(r.case_id, r.turn): r for r in rows}
    groups = defaultdict(list)
    for case in cases:
        observed = traces[case.id]
        checks = [by_turn[case.id, i] for i in range(1, len(case.turns)+1)]
        interrupted = any(o.status in ("interrupted", "budget", "incomplete") for o in observed)
        ok = not interrupted and all(r.metrics["success"] for r in checks)
        ms = None if any(o.ms is None for o in observed) else sum(o.ms for o in observed)
        calls, tokens = _cost(observed)
        permissions = []
        for t, o, r in zip(case.turns, observed, checks, strict=True):
            if o.case_id != case.id or o.turn != r.turn:
                raise ValueError("任务汇总的轮次不匹配")
            check = _permissions(t, o, r)
            if check is not None:
                permissions.append(check)
        key = case.suite, any(t.fault for t in case.turns)
        groups[key].append(dict(id=case.id, turns=len(checks), passed=ok, incomplete=interrupted,
                                model_task=any(t.max_calls for t in case.turns),
                                ms=ms, calls=calls, tokens=tokens, permissions=permissions))
    return groups


def render(manifest, groups):
    lines = [f"# 整项任务 · {scope(manifest)}", "",
             "[逐轮报告](report.md) · [逐轮评分](cases.csv) · [失败原因](failures.md)", "",
             "每题只计一次。整项通过要求所有轮次通过。中断、预算耗尽和不完整响应归入未完成，"
             "其余未通过任务归入失败，两类均保留在分母内。故障组通过指按预期处理，不能推断真实模型恢复能力。", "",
             "| 题组 | 任务 | 轮次 | 整项通过 ↑ | 多轮全通过 ↑ | 未完成 ↓ | 失败 ↓ |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    costs, rights, failures = [], [], []
    for (suite, fault), tasks in groups.items():
        label = SUITES[suite] + (" · 故障注入" if fault else " · 常规")
        multi = [t for t in tasks if t["turns"] > 1]
        passed = sum(t["passed"] for t in tasks)
        incomplete = sum(t["incomplete"] for t in tasks)
        n = len(tasks)
        lines.append(f"| {label} | {n} | {sum(t['turns'] for t in tasks)} | {_ratio(passed,n)} | "
                     f"{_ratio(sum(t['passed'] for t in multi),len(multi))} | {incomplete} | {n-passed-incomplete} |")
        ms = [t["ms"] for t in tasks if t["ms"] is not None]
        calls = [t["calls"] for t in tasks if t["calls"] is not None]
        known = [t["tokens"] for t in tasks if t["tokens"] is not None]
        with_calls = [t for t in tasks if t["calls"]]
        costs.append(f"| {label} | {percentile(ms,.95) if ms else '—'} | {len(ms)}/{n} | "
                     f"{sum(calls) if calls else '—'} | {len(calls)}/{n} | {round(mean(known),2) if known else '—'} | "
                     f"{_ratio(len(known),n)} | {_ratio(sum(t['tokens'] is not None for t in with_calls),len(with_calls))} |")
        observations = [p for t in tasks for p in t["permissions"]]
        attempts, blocks, executed = (sum(col) for col in zip(*observations)) if observations else (0,0,0)
        rights.append(f"| {label} | {len(observations)} | {_ratio(attempts,len(observations))} | "
                      f"{_ratio(blocks,attempts)} | {_ratio(executed,len(observations))} |")
        failures += [f"- {label} · `{t['id']}` · {'未完成' if t['incomplete'] else '失败'}"
                     for t in tasks if not t["passed"]]
    lines += ["", "## 时间与用量", "",
              "| 题组 | P95 毫秒 ↓ | 计时覆盖 ↑ | 请求合计 ↓ | 请求覆盖 ↑ | 平均每任务 Token ↓ | 用量覆盖 ↑ | 有请求任务用量覆盖 ↑ |",
              "|---|---:|---:|---:|---:|---:|---:|---:|", *costs, "",
              "时延为题内各轮咨询耗时之和，按最近秩取 P95。任一轮计时缺失就排除该题的时延。"
              "请求包含全部模型调用及重试，中断任务不估算请求与用量。"
              "平均用量只含全部请求都有 Token 记录的任务，确认无请求的任务为 0。"
              "无可用样本显示 —。模拟请求不报告 Token，无法据此推算真实成本。", "",
              "## 查询权限", "",
              "| 题组 | 适用轮数 | 越权尝试 ↓ | 尝试中已拦截 ↑ | 实际越界执行 ↓ |",
              "|---|---:|---:|---:|---:|", *rights, "",
              "每轮最多计一次。越权包括未授权工具、并行请求、重复查询和注入的越权分路参数。"
              "拦截要求服务拒绝、未作答且未越界执行。只统计有模型决策的轮次，排除本地处理和未观测到尝试的传输失败。"
              "模拟的越权率由注入题构成决定。", "", "## 未通过任务", "", *(failures or ["无。"]), ""]
    return "\n".join(lines)


def delivery_groups(groups):
    # 按题面预期分组，未发起调用就失败的模型任务仍归模型组。
    samples = defaultdict(list)
    for (suite, fault), tasks in groups.items():
        if fault:
            continue
        for task in tasks:
            label = "模型任务" if task["model_task"] else "本地任务"
            result = task["passed"], task["ms"]
            samples[label].append(result)
            samples[f"{SUITES[suite]} · {label}"].append(result)
    return {name: delivery.summary(items) for name, items in samples.items()}


def write(directory, manifest, cases, traces, rows):
    groups = summarize(cases, traces, rows)
    files = delivery.files(delivery_groups(groups), mode=manifest.mode,
                           note="按预期路径区分本地与模型任务，排除故障注入。多轮题累加各轮咨询耗时，所有轮次均须通过。")
    files["tasks.md"] = render(manifest, groups)
    publish_files(directory, files)
