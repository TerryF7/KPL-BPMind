"""离线核对逐手评审与赛场选择的一致性，不推断战术优劣或胜率收益。"""

import argparse
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from itertools import islice

from pydantic import ValidationError

from analytics.decisions import replay
from analytics.events import events
from kpl_core import dataset
from kpl_core.rules import TURNS, WINDOWS

from .. import records
from . import batch
from .report import LABELS
from .stages import BAN_TURNS, CONTINUATIONS, STARTS


def _verify_sample(run: batch.Batch):
    """按原抽样顺序重建题面。小局编号是赛事内普通局序号，不能跨版本直接套用。"""
    if not run.complete or run.dataset_key != records.data_key("replay"):
        raise ValueError("批次未完成或赛事库版本不符")
    turns = {q.turn for q in run.questions}
    bans_only = turns <= BAN_TURNS
    pairs_only = all(t + 1 in CONTINUATIONS for t in turns)
    size = len(run.questions)
    if bans_only:
        size = size * len(TURNS) // len(BAN_TURNS)
    questions, _ = batch.sample(size, run.questions[0].number - 1, all_turns=not pairs_only, league=run.league)
    if bans_only:
        questions = [q for q in questions if q.turn in BAN_TURNS]
    if not batch.plan_key(questions) == run.plan == batch.plan_key(run.questions):
        raise ValueError("重建的题面与批次不符，不能对齐历史动作")


@dataclass(frozen=True)
class Target:
    question: batch.Question
    option: str | None  # 真实动作未进入候选时仍保留该题。


def _targets(questions, drafts):
    groups = {"禁用": [], "单选": [], "整组双选": []}
    simulated = excluded_bans = 0
    for q in questions:
        if q.turn in CONTINUATIONS:
            simulated += 1
            continue
        if q.game > len(drafts):
            raise ValueError("小局编号超出赛事范围")
        game = drafts[q.game - 1]
        if q.source and (q.source.match, q.source.game_id) != (game.match, game.id):
            raise ValueError("历史小局与题源不符")
        index = STARTS.index(q.turn)
        if len(game.turns) != len(WINDOWS):
            raise ValueError("历史手序不符")
        turn = game.turns[index]
        if turn.number != index + 1 or (turn.side + 1, turn.kind) != TURNS[q.turn - 1]:
            raise ValueError("历史轮次、阵营或动作不符")
        if turn.kind == "ban":
            state, _ = next(islice(replay(game), index, None))
            if not turn.heroes or state.blocked.intersection(turn.heroes):
                excluded_bans += 1
                continue
        heroes = frozenset(turn.heroes)
        if len(heroes) != len(WINDOWS[index]):
            raise ValueError("历史选择不完整")
        option = next((o.id for o in q.prepared.options if frozenset(o.hero_ids) == heroes), None)
        kind = "禁用" if turn.kind == "ban" else "单选"
        if len(heroes) == 2:
            kind = "整组双选"
        groups[kind].append(Target(q, option))
    groups["合计"] = [target for group in groups.values() for target in group]
    return groups, simulated, excluded_bans


def _ratio(hits, n):
    return f"{hits}/{n}（{hits/n:.1%}）" if n else "—"


def _role_counts(run, targets, arm, role):
    hits = missing = 0
    for target in targets:
        row = run.results[str(target.question.number)][arm]
        opinion = next((r for r in row.reviews if r.role == role), None)
        if opinion is None:
            missing += 1
        elif opinion.option_id == target.option:
            hits += 1
    return hits, missing


def render(run: batch.Batch):
    _verify_sample(run)
    with closing(dataset.connect(dataset.RELEASE / dataset.ASSET)) as db:
        event, = events(db, run.league)
    groups, simulated, excluded_bans = _targets(run.questions, event.drafts)
    mode = "模拟响应" if run.mode == "mock" else "真实模型"
    lines = [f"# 历史选择一致性 · {run.run} · {mode} · {event.name}", "",
             f"题面 `{run.plan[:12]}`，共 {len(run.questions)} 题。排除模拟补位 {simulated} 题、空禁或无效禁用 {excluded_bans} 题。"
             "双选要求整组相同，忽略顺序。每个可评分窗口只有一个历史目标。", "",
             "| 窗口 | 本地 Recall@1 ↑ | 候选 Recall@3 ↑ |", "|---|---:|---:|"]
    roles = ["| 窗口 | 评审组 | 角色 | 首选 Recall@1 ↑ | 候选覆盖内首选命中 ↑ | 缺失意见 ↓ |",
             "|---|---|---|---:|---:|---:|"]
    for name, targets in groups.items():
        n = len(targets)
        if not n:
            continue
        first = sum(t.option == t.question.prepared.options[0].id for t in targets)
        covered = sum(t.option is not None for t in targets)
        lines.append(f"| {name} | {_ratio(first, n)} | {_ratio(covered, n)} |")
        for arm in run.limits:
            for role, label in (("lineup", "阵容"), ("opponent", "对手")):
                hits, missing = _role_counts(run, targets, arm, role)
                roles.append(f"| {name} | {LABELS[arm]} | {label} | {_ratio(hits, n)} | "
                             f"{_ratio(hits, covered)} | {missing} |")
    return "\n".join([*lines, "", *roles, "",
                      "首选按全部可评分窗口计算。覆盖内指标仅统计历史目标进入前三候选的窗口。"
                      "两项都将缺失意见计为未命中。不同角色分别计分，不能推断战术优劣或胜率收益。"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run")
    args = parser.parse_args(argv)
    try:
        with records.lock(args.run):
            run = batch.read(args.run)
        print(render(run))
    except ValidationError:
        parser.error("答卷或题面格式错误")
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
