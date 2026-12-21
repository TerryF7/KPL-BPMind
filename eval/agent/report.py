"""从逐轮评分生成同一批次的本地核对材料。"""

from pathlib import Path
from tempfile import TemporaryDirectory

from eval.shared.files import dump, write_csv

from . import records
from .schemas import Manifest, Score
from .scoring import LABELS, summarize

SUITES = {
    "synthetic": "合成回归",
    "review": "真实赛事复盘",
    "replay": "年总受限回放",
    "diverse": "多样化问答",
}


def publish_files(folder, files):
    """先比对整组已有报告，只补充尚未生成的文件。"""
    for name, content in files.items():
        path = folder / name
        if path.is_symlink() or (path.exists() and path.read_text(encoding="utf-8") != content):
            raise ValueError(f"复算结果不同，保留已有报告 {name}")
    for name, content in files.items():
        path = folder / name
        if not path.exists():
            records.atomic(path, content)


def _publish(folder: Path, report: str, metrics: dict, rows, failures: str):
    """先生成完整报告。复算不覆盖曾经保存的材料。"""
    folder.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder.parent) as tmp:
        staged = Path(tmp) / "report"
        staged.mkdir()
        (staged / "report.md").write_text(report, encoding="utf-8")
        (staged / "failures.md").write_text(failures, encoding="utf-8")
        dump(staged / "metrics.json", metrics)
        write_csv(staged / "cases.csv", rows)
        if not folder.exists():
            staged.rename(folder)
            return
        for source in staged.iterdir():
            old = folder / source.name
            if not old.is_file() or old.read_bytes() != source.read_bytes():
                raise ValueError(f"已有报告不完整或复算结果不同，保留原文件 {old}")


def cell(value):
    return " ".join(str(value).splitlines()).replace("|", r"\|")


def display(key, value):
    if value is None:
        return "—"
    if key in ("calls", "tokens", "p50_ms", "p95_ms") or key.endswith("_tokens"):
        return f"{value:,.2f}"
    return f"{value:.2%}"


def scope(manifest):
    mode = "离线模拟" if manifest.mode == "mock" else "真实模型"
    return (f"{manifest.run}（{mode}，{cell(manifest.model)}，"
            f"代码 {manifest.code[:12]}，提示 {manifest.prompts[:12]}）")


def _failures(manifest, rows):
    lines = [f"# 失败案例 · {scope(manifest)}", ""]
    failed = [r for r in rows if r.failures]
    if not failed:
        return "\n".join([*lines, "本批次没有未通过的检查。", ""])
    lines += ["| 题组 | 题号 | 轮次 | 问题 | 状态 | 失败原因 |", "|---|---|---:|---|---|---|"]
    for r in failed:
        lines.append(f"| {SUITES[r.suite]} | {cell(r.case_id)} | {r.turn} | {cell(r.question)} | "
                     f"{cell(r.status)} | {cell('、'.join(r.failures))} |")
    return "\n".join([*lines, ""])


def _details(rows):
    keys = sorted({key for row in rows for key in row.metrics})
    for row in rows:
        yield dict(suite=row.suite, case_id=row.case_id, turn=row.turn, question=row.question,
                   status=row.status, failures="、".join(row.failures),
                   **{k: row.metrics.get(k) for k in keys})


def write(directory: Path, manifest: Manifest, rows: list[Score]) -> None:
    if not rows:
        raise ValueError("空批次无法生成报告")
    metrics = summarize(rows)
    lines = [f"# BP 咨询 Agent 评估 · {scope(manifest)}", "",
             f"批次创建于 {manifest.created}。数据摘要 {manifest.dataset[:12]}，题库摘要 {manifest.plan[:12]}。", ""]
    if manifest.mode == "mock":
        lines += ["本批次由脚本模拟模型，验证咨询链路、工具约束和错误处理。"
                  "模型自主选择工具、组织回答的能力及线上耗时均未测量。", ""]
    lines += ["任务按轮评分。各指标只统计适用的轮次，失败保留在适用分母中。"
              "比例列按事件发生率展示，↑ 越高越好，↓ 越低越好。无适用样本或缺少观测时标为 —，"
              "缺失 Token 不补零。开放式回答只核验明确事实和约束，战术优劣未评分。", "",
              "[逐轮评分](cases.csv) · [失败案例](failures.md) · [分组指标](metrics.json)", ""]
    for suite, group in metrics.items():
        subset = [r for r in rows if r.suite == suite]
        lines += [f"## {SUITES[suite]}", "",
                  f"共 {len({r.case_id for r in subset})} 题、{len(subset)} 轮，"
                  f"其中 {sum(bool(r.failures) for r in subset)} 轮有检查未通过。", "",
                  "| 指标 | 有效轮数 | 结果 |", "|---|---:|---:|"]
        for key, item in group.items():
            lines.append(f"| {LABELS[key]} | {item['n']} | {display(key, item['value'])} |")
        invoked = [r for r in subset if r.metrics.get("calls")]
        delivered = sum(r.metrics["success"] for r in invoked)
        if delivered and all(r.metrics.get("tokens") is not None for r in invoked):
            cost = sum(r.metrics["tokens"] for r in invoked) / delivered
            lines.extend(["", f"含失败开销，每个通过的模型问答轮次平均使用 {cost:,.1f} Token。"])
        lines.append("")
    _publish(directory, "\n".join(lines), metrics, _details(rows), _failures(manifest, rows))
