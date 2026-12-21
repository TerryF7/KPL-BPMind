"""离线核对同一配置的多次采集。每题只占一个分母，按题号对齐。"""

import argparse
import json
import sqlite3
from collections import defaultdict
from dataclasses import dataclass

from pydantic import ValidationError

from . import cases, records, tasks
from .delivery import DEADLINE_MS
from .pairs import batch, report
from .scoring import score


@dataclass(frozen=True)
class Outcome:
    passed: bool
    ms: int | None
    choices: tuple[tuple[str, str], ...] = ()


def summarize(samples, *, pairs=False):
    """通过状态波动和评审选择波动分别计数，整组失败不计稳定通过。"""
    keys = samples[0].keys()
    if not keys or any(s.keys() != keys for s in samples[1:]):
        raise ValueError("重复实验的题号不一致或为空")
    every, variable, timely, consistent = [], [], [], []
    for key in keys:
        rows = [sample[key] for sample in samples]
        if all(r.passed for r in rows):
            every.append(key)
            if all(r.ms is not None and r.ms <= DEADLINE_MS for r in rows):
                timely.append(key)
            if rows[0].choices and len({r.choices for r in rows}) == 1:
                consistent.append(key)
        elif any(r.passed for r in rows):
            variable.append(key)
    return dict(n=len(keys), passed_every=len(every), timely_every=len(timely),
                passed_never=len(keys)-len(every)-len(variable), variable=variable,
                same_choices=len(consistent) if pairs else None)


def _qa(run):
    with records.lock(run):
        manifest = records.read_manifest(run)
        questions = cases.load(manifest.suite, manifest.mode)
        observed = records.read(manifest, questions)
    scores = [score(c, o) for c in questions for o in observed[c.id]]
    groups = defaultdict(dict)
    for (_, fault), items in tasks.summarize(questions, observed, scores).items():
        if not fault:
            for item in items:
                label = "模型任务" if item["model_task"] else "本地任务"
                groups[label][item["id"]] = Outcome(item["passed"], item["ms"])
    fields = manifest.model_dump(exclude={"run", "created", "revision"})
    return fields, groups


def _reviews(run):
    with records.lock(run):
        current = batch.read(run)
    fields = current.model_dump(exclude={"run", "created", "revision", "questions", "results"})
    fields["routes"] = [q.dual for q in current.questions]
    groups = defaultdict(dict)
    for group in report.groups(current):
        for q in current.questions:
            row = group.row(q)
            choices = tuple(sorted((r.role, r.option_id) for r in row.reviews))
            groups[group.arm][q.number] = Outcome(row.full, row.ms, choices)
    return fields, groups


def compare(runs, *, pairs=False):
    if len(set(runs)) != len(runs) or len(runs) < 2:
        raise ValueError("请指定至少两个不同的独立批次")
    load = _reviews if pairs else _qa
    first, base = load(runs[0])
    samples = [base]
    for run in runs[1:]:
        fields, groups = load(run)
        if fields != first or groups.keys() != base.keys():
            raise ValueError("重复实验要求相同题面、数据、模型、预算、分流和源码")
        samples.append(groups)
    return dict(runs=runs, mode=first["mode"], model=first["model"], repeats=len(runs),
                deadline_ms=DEADLINE_MS,
                groups={name: summarize([s[name] for s in samples], pairs=pairs) for name in base})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--pairs", action="store_true", help="逐手评审，默认问答")
    parser.add_argument("runs", nargs="+", help="两个或更多同题批次")
    args = parser.parse_args(argv)
    try:
        result = compare(args.runs, pairs=args.pairs)
    except ValidationError:
        parser.error("答卷格式有误")
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
