"""按题组、对话和轮次配对，使用两批均有观测的同一组样本。"""

from collections import defaultdict

from .report import SUITES, cell, display, scope
from .schemas import Manifest, Score
from .scoring import LABELS, summarize


def _indexed(rows):
    index = {(row.suite, row.case_id, row.turn): row for row in rows}
    if not index or len(index) != len(rows):
        raise ValueError("批次为空或题号、轮次重复")
    return index


def _paired(before, after):
    left, right = _indexed(before), _indexed(after)
    if left.keys() != right.keys():
        raise ValueError("对比批次的题号或轮次不匹配")
    for key, a in left.items():
        b = right[key]
        if a.question != b.question:
            raise ValueError("同题文本不同")
        # 例如一侧缺少 Token，另一侧该轮的 Token 也不纳入比较。
        common = {k for k, v in a.metrics.items() if v is not None and b.metrics.get(k) is not None}
        yield tuple(row.model_copy(update={"metrics": {k: v if k in common else None
                                                      for k, v in row.metrics.items()}}) for row in (a, b))


def compare(left: Manifest, before: list[Score], right: Manifest, after: list[Score]) -> str:
    if (left.plan, left.dataset, left.mode) != (right.plan, right.dataset, right.mode):
        raise ValueError("比较要求相同的题库、数据来源和调用模式")
    pairs = list(_paired(before, after))
    old, new = (summarize(list(side)) for side in zip(*pairs))
    changes = defaultdict(list)
    for a, b in pairs:
        for key, previous in a.metrics.items():
            if isinstance(previous, bool) and previous != b.metrics[key]:
                better = b.metrics[key] == LABELS[key].endswith("↑")
                changes[a.suite, key, better].append(f"{cell(a.case_id)} 第 {a.turn} 轮")

    lines = ["# BP 咨询 Agent 配对比较", "", f"- 对照为 {scope(left)}", f"- 新版为 {scope(right)}", "",
             "每项只比较双方均有观测的同题同轮，配对数可能小于单批有效轮数。"
             "质量指标列出逐轮变化，性能指标只比较配对汇总值。战术优劣未评分。", ""]
    if left.mode == "mock":
        lines += ["模拟模式只验证脚本驱动的系统行为，无法推断真实模型能力或线上耗时。", ""]
    for suite, group in old.items():
        lines += [f"## {SUITES[suite]}", "",
                  "| 指标 | 配对轮数 | 对照 | 新版 | 改善案例 | 退步案例 |", "|---|---:|---:|---:|---|---|"]
        for key, metric in group.items():
            other = new[suite][key]
            if metric["n"] != other["n"]:
                raise ValueError("同题指标分母不一致")
            improved, regressed = ("、".join(changes[suite, key, good]) or "—" for good in (True, False))
            lines.append(f"| {LABELS[key]} | {metric['n']} | {display(key, metric['value'])} | "
                         f"{display(key, other['value'])} | {improved} | {regressed} |")
        lines.append("")
    return "\n".join(lines)
