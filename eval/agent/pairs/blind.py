"""把两份通过核验的意见匿名呈现。默认只导出离线评分页。"""

import argparse
import asyncio
import json
import random
import secrets
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from bpmind.model.connection import CoachError

from .. import records
from ..schemas import Record
from . import report
from .batch import read

RUBRIC = {
    "grounding": ["事实契合", "战术判断与已知局面和引用相符"],
    "synergy": ["阵容配合", "两名候选的职责和配合具体"],
    "pressure": ["对手预判", "说清对方威胁和己方反制"],
    "execution": ["临场应变", "风险明确，措施针对风险且可执行"],
}
Vote = Literal["A", "B", "tie", "skip"]


class Votes(Record):
    grounding: Vote
    synergy: Vote
    pressure: Vote
    execution: Vote


class Rating(Record):
    id: str
    votes: Votes


class Ballot(Record):
    packet: str
    rows: list[Rating]


def _views(row):
    roles = {"lineup": "阵容分析", "opponent": "对手分析"}
    by_role = {v.role: v for v in row.reviews}
    return [dict(role=label, option=by_role[role].option_id,
                 **by_role[role].model_dump(include={"refs", "judgment", "risk", "response"}))
            for role, label in roles.items()]


def make_packet(left, right, seed):
    """只传递两方共同看到的题面及评审内容，不暴露组别、编号、延迟或程序对比。"""
    qs = [q for q in left.batch.questions if left.row(q).full and right.row(q).full]
    if not qs:
        raise ValueError("没有两组均完整交付的题，无法盲评")
    rng = random.Random(seed)
    rng.shuffle(qs)
    order = [i % 2 == 0 for i in range(len(qs))]
    rng.shuffle(order)
    items, key = [], {}
    for q, reverse in zip(qs, order, strict=True):
        a, b = (right, left) if reverse else (left, right)
        token = records.digest([seed, q.number])[:16]
        key[token] = (q.number, reverse)
        options = [dict(id=o.id, title=o.title, facts={f.id: f.text for f in o.facts}) for o in q.prepared.options]
        items.append(dict(id=token, source=q.prepared.source, options=options,
                          A=_views(a.row(q)), B=_views(b.row(q))))
    return dict(packet=records.digest([items, RUBRIC]), items=items, rubric=RUBRIC), key


def export(series, *, existing=False):
    # 对照与同批单、双分开保存。评分页里不包含还原顺序的种子。
    if len(series) < 2:
        raise ValueError("请指定同题两组或两个可比较的批次")
    left, right = series[:2]
    folder = report.directory(series)
    key = records.directory(right.batch.run) / f"blind-{left.batch.run}-{left.arm}.key"
    if key.is_symlink():
        raise ValueError("盲评密钥文件不能为符号链接")
    target = folder / "blind.html"
    if not key.exists():
        if existing or target.exists():
            raise ValueError("评分页已有内容但缺少原顺序，保留原文件")
        records.atomic(key, secrets.token_hex(32))
    packet, mapping = make_packet(left, right, key.read_text(encoding="utf-8"))
    if existing:
        # 复算只需原题面、呈现顺序和评分，与 HTML 样式无关。
        return packet, mapping
    folder.mkdir(parents=True, exist_ok=True)
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    safe = json.dumps(packet, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    html = template.replace("__PACKET__", safe)
    if target.is_symlink() or (target.exists() and target.read_text(encoding="utf-8") != html):
        raise ValueError("原评分页与当前内容不同，保留原文件")
    if not target.exists():
        records.atomic(target, html)
    return packet, mapping


def normalize(votes, reverse):
    sides = {"A": "right" if reverse else "left", "B": "left" if reverse else "right"}
    return {k: sides.get(v, v) for k, v in votes.model_dump().items()}


def grade(ballot, packet, key):
    if ballot.packet != packet["packet"] or [r.id for r in ballot.rows] != list(key):
        raise ValueError("评分不属于此份盲评或有遗漏、重复及乱序")
    return {key[r.id][0]: normalize(r.votes, key[r.id][1]) for r in ballot.rows}


def results(series, ratings, *, model=False):
    left, right = series[:2]
    lines = ["# 双选会商盲评", "", f"还原随机顺序后，左列为 {left.label}，右列为 {right.label}。"
             f"仅评两组都交付的 {len(ratings)} / {len(left.batch.questions)} 题。"
             "评分不替代完整交付率或实战验证。", ""]
    if model:
        lines += ["模型盲评每题交换 A、B 位置各评一次。还原顺序后两次必须一致，否则记为不稳定。"
                  "任一次无法判断或请求失败分别单列。同模型可能偏爱自己的表达，不能替代教练。", ""]
    columns = ["left", "right", "tie", "skip", "unstable", "missing"]
    lines += report._table(["维度", "左组优", "右组优", "相当", "难判断", "不稳定", "缺失", "p"],
                           [[label, *[counts[v] for v in columns], report.sign_test(counts["left"], counts["right"])]
                            for k, (label, _) in RUBRIC.items()
                            for counts in [Counter(row[k] for row in ratings.values())]])
    lines += ["双侧精确符号检验仅统计明确偏向某一组的题，未校正多重比较。相同系列的题可能相关。", ""]
    names = dict(zip(columns, ["左", "右", "相当", "难判断", "不稳定", "缺失"]))
    lines += report._table(["题号", *[label for label, _ in RUBRIC.values()]],
                           [[i, *[names[row[k]] for k in RUBRIC]] for i, row in sorted(ratings.items())])
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"))
    source.add_argument("--run", help="对照同批单、双评审")
    parser.add_argument("--arm", choices=("single", "dual"), help="跨批次评审组，默认 dual")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--ratings", type=Path, help="复算已填完的评分表")
    action.add_argument("--model-ratings", action="store_true", help="离线复算已保存的双向模型评分")
    action.add_argument("--live", action="store_true", help="独立发起双向模型盲评，可能产生费用")
    parser.add_argument("--max-calls", type=int, help="模型盲评累计请求上限")
    args = parser.parse_args(argv)
    if args.arm and not args.compare:
        parser.error("--arm 仅用于跨批次对照")
    if (args.live and (args.max_calls or 0) < 2) or (not args.live and args.max_calls is not None):
        parser.error("仅 --live 使用 --max-calls，且至少预留 2 次")
    try:
        names = args.compare or [args.run]
        if args.compare:
            with records.lock(names[0]):
                first = read(names[0])
        with records.lock(names[-1], write=True):
            last = read(names[-1])
            series = report.groups(first, last, args.arm or "dual") if args.compare else report.groups(last)
            if args.live and any(g.batch.mode != "live" for g in series):
                raise ValueError("仅对真实交付意见发起模型盲评")
            packet, key = export(series, existing=bool(args.ratings or args.model_ratings))
            folder = report.directory(series)
            if args.ratings:
                ballot = Ballot.model_validate_json(args.ratings.read_bytes())
                print(results(series, grade(ballot, packet, key)))
            elif args.model_ratings:
                from .judge import rescore
                print(rescore(series, packet, key))
            elif args.live:
                from .judge import judge
                asyncio.run(judge(series, packet, key, args.max_calls))
            else:
                print(f"{len(key)} 道同题盲评，页面可离线填写。{folder / 'blind.html'}")
    except (ValidationError, ExceptionGroup):
        parser.error("答卷或评分未完成、格式错误，或盲评中断。请核对批次。")
    except (OSError, ValueError, CoachError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
