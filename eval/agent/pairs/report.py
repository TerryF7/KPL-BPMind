"""同题同口径。完整交付、两方分歧和证据差异分别计算。"""

import json
from collections import Counter
from dataclasses import dataclass
from math import comb

from .. import delivery, records
from ..metrics.efficiency import percentile
from ..report import cell, publish_files
from .batch import Batch, Question, Result, ban_subset
from .stages import BAN_TURNS, CONTINUATIONS, PHASES, STARTS

LABELS = {"single": "单 Agent", "dual": "双 Agent", "adaptive": "按需回放"}


@dataclass(frozen=True)
class Group:
    batch: Batch
    arm: str
    bans: Batch | None = None

    @property
    def label(self):
        return f"{self.batch.run} · {LABELS[self.arm]}"

    def row(self, q):
        arm = self.arm
        if arm == "adaptive":
            arm = "dual" if q.dual else "single"
        source = self.bans if self.bans and q.turn in BAN_TURNS else self.batch
        return source.results[str(q.number)][arm]


def groups(batch, other=None, arm="dual", *, bans=None):
    if not batch.complete or (other and not other.complete):
        raise ValueError("批次未完成，不补发请求或生成不完整报告")
    if bans:
        if other or not bans.complete or not any(q.turn not in BAN_TURNS for q in batch.questions):
            raise ValueError("禁用复测需要完整的逐手批次和一份单独的禁用答卷")
        expected = ban_subset(batch)
        fields = ("dataset_key", "mode", "model", "provider", "limits", "effort", "menu", "common_prompt", "plan")
        if (any(getattr(expected, k) != getattr(bans, k) for k in fields)
                or [q.dual for q in expected.questions] != [q.dual for q in bans.questions]):
            raise ValueError("禁用复测的题面、数据、模型、预算或分流与原批次不一致")
    if other:
        if batch.run == other.run:
            raise ValueError("比较需要两个不同批次")
        if (batch.plan, batch.dataset_key, batch.mode) != (other.plan, other.dataset_key, other.mode):
            raise ValueError("批次题面、数据或调用模式不同")
        if arm not in batch.limits or batch.limits[arm] != other.limits.get(arm):
            raise ValueError("请选用两批均有且输出预算一致的评审组")
        return [Group(batch, arm), Group(other, arm)]
    if len(batch.limits) == 2:
        if batch.limits["single"] != 2 * batch.limits["dual"]:
            raise ValueError("同批单、双评审的总输出上限不同")
        return [Group(batch, name, bans) for name in LABELS]
    return [Group(batch, next(iter(batch.limits)), bans)]


def difference(q: Question, row: Result):
    """核对两组候选的必引对手事实。不能用争抢人数相等代替争抢对象相同。"""
    if not row.split:
        return None
    choices = {r.option_id for r in row.reviews}
    evidence = [{f.id.removeprefix(o.id + "_"): f.text for f in o.facts if f.id.endswith(("_contest", "_last"))}
                for o in q.prepared.options if o.id in choices]
    if any("未知" in text for facts in evidence for text in facts.values()):
        return "unknown"
    for facts in evidence:
        targets, _, gaps = facts["contest"].partition("。")
        facts["contest"] = (frozenset(targets.removeprefix("双方争抢点：").split("、")), gaps)
    return "same" if evidence[0] == evidence[1] else "different"


def _quantile(values, q):
    return percentile(values, q) if values else None


def _by_role(rows):
    """模型耗时按角色看，不将并行耗时相加。每个分项按有观测的请求独立计数。"""
    roles = {}
    for role in ("combined", "lineup", "opponent"):
        calls = [row.calls[role] for row in rows if role in row.calls]
        if not calls:
            continue
        times = [c.ms for c in calls]
        stats = roles[role] = dict(n=len(calls), p50=_quantile(times, .5), p95=_quantile(times, .95))
        for field in ("input", "output", "cached", "reasoning"):
            values = [getattr(c.usage, field) for c in calls if c.usage and getattr(c.usage, field) is not None]
            stats[field] = {"n": len(values), "sum": sum(values) if values else None}
    return roles


def summary(group, questions):
    rows = [group.row(q) for q in questions]
    full = sum(r.full for r in rows)
    times = [r.ms for r in rows if r.ms is not None]
    usage = [r.tokens for r in rows if r.tokens is not None]
    total = sum(usage) if rows and len(usage) == len(rows) else None
    differences = Counter(difference(q, r) for q, r in zip(questions, rows))
    turns = {q.turn for q in group.batch.questions}
    turns = sorted(turns if turns - {6, 8, 18} else {6, 8, 18})
    stats = dict(n=len(rows), full=full, opinions=sum(len(r.reviews) for r in rows),
                split=sum(r.split for r in rows), different=differences["different"],
                same=differences["same"], unknown=differences["unknown"],
                requests=sum(r.requests for r in rows), tokens=total, usage_n=len(usage),
                per_full=round(total / full) if full and total is not None else None,
                p50=_quantile(times, .50), p95=_quantile(times, .95), latency_n=len(times),
                failures=dict(sorted(Counter(f for r in rows for f in r.failures.values()).items())),
                by_turn={str(turn): [sum(q.turn == turn and group.row(q).full for q in questions),
                                     sum(q.turn == turn for q in questions)] for turn in turns})
    if any(row.calls for row in rows):
        stats["roles"] = _by_role(rows)
    return stats


def _cost_table(stats):
    labels = {"combined": "合并请求", "lineup": "阵容", "opponent": "对手"}
    body = []
    for name, group in stats.items():
        for role, costs in group.get("roles", {}).items():
            totals = [costs[field] for field in ("input", "output", "cached", "reasoning")]
            body.append([name, labels[role], costs["n"], costs["p50"], costs["p95"],
                         *[f"{c['sum']} / {c['n']}" if c["n"] else None for c in totals]])
    if not body:
        return []
    return ["各角色独立计时。用量列为 Token 合计 / 已报告请求数。缓存包含在输入中，推理包含在输出中。"
            "旧批次缺失明细时不补算。", ""] + _table(
        ["评审组", "请求", "次数", "P50 ms ↓", "P95 ms ↓", "输入 ↓", "输出 ↓", "其中缓存", "其中推理"], body)


def sign_test(left, right):
    """双侧精确符号检验，忽略平局。无偏向任何一方的观测时不报告 p 值。"""
    n, k = left + right, min(left, right)
    if not n:
        return None
    p = min(1., 2 * sum(comb(n, i) for i in range(k + 1)) / 2**n)
    return float(f"{p:.5g}")


def paired(left, right, field):
    counts = Counter()
    for q in left.batch.questions:
        a, b = field(left.row(q)), field(right.row(q))
        if a is None or b is None:
            continue
        counts["tie" if a == b else "left" if a > b else "right"] += 1
    return [counts["left"], counts["right"], counts["tie"], sign_test(counts["left"], counts["right"])]


def _row(*values):
    return "| " + " | ".join(cell(x) if x is not None else "—" for x in values) + " |"


def _table(header, body):
    return [_row(*header), "|" + "---|" * len(header), *(_row(*row) for row in body), ""]


def _choice(r):
    choices = r.failures | {v.role: v.option_id for v in r.reviews}
    return " / ".join(choices[k] for k in ("lineup", "opponent"))


def render(series):
    first = series[0].batch
    questions = first.questions
    if len({g.label for g in series}) != len(series):
        raise ValueError("比较需要不同批次或不同评审组")
    all_turns = any(q.turn + 1 not in CONTINUATIONS for q in questions)
    lines = ["# 逐手会商同题对照" if all_turns else "# 双选会商同题对照", "",
             f"共 {len(questions)} 个不同小局，题面摘要 {first.plan[:12]}。仅含有合法候选的窗口。", ""]
    if questions[0].source:
        lines += [f"跨届补充检验 · {first.league}。赛前统计截止 {first.cutoff}（不含当日），与正式留出分开报告。", ""]
    if any(q.turn in CONTINUATIONS for q in questions):
        lines += ["第 7、9、19 手假设刚确认本地首组的第一位英雄，不还原真实连选顺序。其余取决策前真实窗口。"
                  "按需回放使用请求前冻结的分流，不依据结果重新选择。", ""]
    if first.mode == "mock":
        lines += ["模拟模型仅核对流程，不能评价模型能力、费用或线上延迟。", ""]
    if bans := series[0].bans:
        lines += [f"本报告合并两次采集。禁用 {len(bans.questions)} 题来自 {bans.run}（源码 {bans.code[:12]}），"
                  f"其余选人题复用 {first.run}（源码 {first.code[:12]}）。原始答卷不变。"
                  "表中仅计各路径选入的请求，不能当成本次实验的实际账单。", ""]
    for g in series[:2]:
        mode = {"low": "，显式低推理", "none": "，关闭思考，限定引用范围", None: ""}[g.batch.effort]
        if g.batch.common_prompt:
            mode = "，关闭思考，通用提示词与自由短评"
        elif g.batch.menu:
            mode += "，模型选择预设战术短语"
        code = "" if g.bans else f"源码 {g.batch.code[:12]}，"
        lines.append(f"- {g.label}，模型 {cell(g.batch.model)}，{code}"
                     f"每次输出上限 {g.batch.limits[g.arm]} Token{mode}。")
    lines += ["", "完整交付要求双方均通过。请求含中断预留，耗时从建立会话到核验，分位数取最近秩。"
              "每份完整用量含失败开销，用量缺失时不推算总数。按需组仅复用已采集结果。", ""]
    metrics = {}
    if bans:
        metrics["sources"] = {stage: dict(run=b.run, code=b.code, plan=b.plan, requests=b.used)
                              for stage, b in (("original", first), ("bans", bans))}
    header = ["评审组", "题数", "完整 ↑", "有效意见 ↑", "分歧", "请求 ↓", "总 Token ↓", "每份完整 Token ↓",
              "用量已知题数", "P50 ms ↓", "P95 ms ↓", "耗时已知题数"]
    cols = ["n", "full", "opinions", "split", "requests", "tokens", "per_full", "usage_n", "p50", "p95", "latency_n"]
    for key, title, selected in [("all", "全部题目", questions), ("common", "前两组均完整交付",
                                  [q for q in questions if all(g.row(q).full for g in series[:2])])]:
        if key == "common" and len(series) == 1:
            continue
        stats = metrics[key] = {g.label: summary(g, selected) for g in (series if key == "all" else series[:2])}
        lines += [f"## {title}", ""] + _table(header, [[name, *[row[c] for c in cols]] for name, row in stats.items()])
        if all_turns:
            lines += _table(["评审组", "分歧且对手依据不同", "分歧但依据相同", "分歧且含未知"],
                            [[name, s["different"], s["same"], s["unknown"]] for name, s in stats.items()])
        else:
            lines += _table(["评审组", "第 6 手完整 ↑", "第 8 手完整 ↑", "第 18 手完整 ↑", "分歧且对手依据不同",
                         "分歧但依据相同", "分歧且含未知"],
                        [[name, *[f"{v}/{n}" if n else None for v, n in s["by_turn"].values()],
                          s["different"], s["same"], s["unknown"]] for name, s in stats.items()])
        if key == "all":
            lines += _cost_table({g.label: stats[g.label] for g in series[:2]})
    if all_turns:
        stages = metrics["stages"] = {}
        for phase, turns in {"真实窗口合计": STARTS, **PHASES}.items():
            selected = [q for q in questions if q.turn in turns]
            if not selected:
                continue
            stages[phase] = {g.label: summary(g, selected) for g in series}
        lines += ["## 分阶段核对", "", "真实窗口合计不含模拟补位。分阶段样本较少，仅用于定位差异。", ""]
        lines += _table(["阶段", *header], [[phase, label, *[stats[c] for c in cols]]
                         for phase, groups in stages.items() for label, stats in groups.items()])
        lines += _table(["手次", "前缀", "自适应双路题数", *[g.label + " 完整 ↑" for g in series]], [
            [turn, "模拟" if turn in CONTINUATIONS else "真实", sum(q.dual for q in questions if q.turn == turn),
             *["/".join(map(str, metrics["all"][g.label]["by_turn"][str(turn)])) for g in series]]
            for turn in sorted({q.turn for q in questions})])
    if len(series) > 1:
        left, right = series[:2]
        pairs = metrics["paired"] = {
            "完整交付": paired(left, right, lambda r: r.full),
            "耗时更短": paired(left, right, lambda r: -r.ms if r.ms is not None else None),
            "用量更低": paired(left, right, lambda r: -r.tokens if r.tokens is not None else None),
            "完整交付时两方意见不同": paired(left, right, lambda r: r.split if r.full else None)}
        lines += ["## 同题配对", "", "仅计双方都有观测的题。用双侧精确符号检验，忽略平局，未校正多重比较。"
                  "同系列题可能相关，分歧及引用差异不代表战术更优。", ""]
        lines += _table(["指标", left.label, right.label, "相同", "p"], [[k, *v] for k, v in pairs.items()])
    lines += ["## 缺失意见", "", "每条缺失意见仅计首个原因，表达限制不等同于事实错误。", ""]
    lines += _table(["评审组", "原因", "次数 ↓"], [[k, reason, count] for k, s in metrics["all"].items()
                                                for reason, count in s["failures"].items()])
    lines += ["## 逐题核对", "", "各列按阵容、对手顺序显示候选编号或缺失原因。", ""]
    lines += _table(["题号", "手次", *[g.label for g in series]],
                    [[q.number, q.turn, *[_choice(g.row(q)) for g in series]] for q in questions])
    return "\n".join(lines), metrics


def directory(series):
    folder = records.directory(series[-1].batch.run, reports=True)
    if series[0].bans:
        folder /= f"with-bans-{series[0].bans.run}"
    elif series[0].batch.run != series[-1].batch.run:
        folder /= f"vs-{series[0].batch.run}-{series[0].arm}"
    if folder.is_symlink():
        raise ValueError("报告目录不能为符号链接")
    return folder


def _paired_usage(series):
    """缺报时另列两组都能计量的同题子集，不覆盖正文中的全量未知。"""
    if len(series) < 2 or series[0].batch.mode != "live":
        return None
    groups = series[:2]
    qs = groups[0].batch.questions
    measured = [q for q in qs if all(g.row(q).tokens is not None for g in groups)]
    if len(measured) == len(qs):
        return None
    lines = ["# 同题用量覆盖", "", f"两组均报告用量的题目共 {len(measured)} / {len(qs)} 题。"
             "保留已计量的失败开销。缺报不填零，完整交付率仍以全部题目为准。", ""]
    lines += _table(["评审组", "配对题总 Token ↓", "其中完整 ↑", "本组缺报题号"], [
        [g.label, sum(g.row(q).tokens for q in measured) if measured else None,
         sum(g.row(q).full for q in measured),
         "、".join(str(q.number) for q in qs if g.row(q).tokens is None) or "无"]
        for g in groups])
    return "\n".join(lines)


def delivery_groups(series):
    stats = {}
    for group in series:
        samples = [(q.turn, group.row(q)) for q in group.batch.questions]
        stats[group.label] = delivery.summary((r.full, r.ms) for _, r in samples)
        for phase, turns in PHASES.items():
            selected = [r for turn, r in samples if turn in turns]
            if selected:
                stats[f"{group.label} · {phase}"] = delivery.summary((r.full, r.ms) for r in selected)
    return stats


def write(series, *, subset=None):
    folder = directory(series)
    if subset == "bans":
        folder = folder.with_name(folder.name + "-bans")
        if folder.is_symlink():
            raise ValueError("报告目录不能为符号链接")
    report, metrics = render(series)
    folder.mkdir(parents=True, exist_ok=True)
    files = {"report.md": report, "metrics.json": json.dumps(metrics, ensure_ascii=False, indent=2)}
    files.update(delivery.files(delivery_groups(series), mode=series[0].batch.mode,
                                note="两份意见都通过才计完整交付。计时从建立会话到核验结束，不含候选构造。按需组复用原答卷。"))
    if paired := _paired_usage(series):
        files["paired-usage.md"] = paired
    publish_files(folder, files)
    return folder
