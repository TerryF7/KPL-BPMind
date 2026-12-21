"""双选或普通局逐手会商等预算评估。默认预览，不读取连接或调用模型。"""

import argparse
import asyncio
import sqlite3
from collections import Counter

from pydantic import ValidationError

from bpmind.model.connection import CoachError
from kpl_core.competitions import EVALUATION_HOLDOUT

from .. import records
from . import batch, report
from .runner import collect
from .stages import BAN_TURNS


def load(name):
    with records.lock(name):
        return batch.read(name)


def progress(number, arm, row):
    print(f"第 {number} 题 {arm}，{len(row.reviews)} 条意见，{row.ms} ms，"
          f"{row.tokens if row.tokens is not None else '未知'} Token", flush=True)


def execute(args):
    if args.compare:
        loaded = [load(name) for name in args.compare]
        if args.ban_only:
            loaded = [batch.ban_subset(b) for b in loaded]
        return report.groups(*loaded, arm=args.arm or "dual")
    if args.run:
        records.directory(args.run)
        if not (args.live or args.mock):
            return report.groups(load(args.run), bans=load(args.with_bans) if args.with_bans else None)
    arms = list(batch.LIMITS) if args.arm is None else [args.arm]
    league = args.league or EVALUATION_HOLDOUT
    scope = "正式留出" if league == EVALUATION_HOLDOUT else "跨届补充检验"
    print(f"{scope} · 赛事 {league} · 仅用 {batch.LEAGUE_START[league]} 之前的历史统计。")
    if args.all_turns:
        questions, names = batch.sample(args.size or 20, args.offset or 0, all_turns=True, league=league)
        if args.ban_only:
            questions = [q for q in questions if q.turn in BAN_TURNS]
            print("仅保留原题号对应的禁用窗口。")
        else:
            print("每 20 题中有 17 个真实窗口、3 个模拟补位。")
        print(f"自适应会独立评审 {sum(q.dual for q in questions)} 题。")
    else:
        questions, names = batch.sample(args.size or 30, args.offset or 0, league=league)
    cost = sum(batch.COST[a] for a in arms)
    print(f"第 {questions[0].number} 至 {questions[-1].number} 题，手次分布 "
          f"{dict(Counter(q.turn for q in questions))}，最多 {cost * len(questions)} 次请求。")
    if not args.run:
        return None
    connection = None
    if args.live:
        from bpmind.model import store
        if args.max_calls < cost:
            raise ValueError("上限不足一整题")
        connection = store.current().connection
    current = batch.Batch.create(args.run, questions, arms, connection, args.max_calls,
                                 low_effort=args.low_effort, common_prompt=args.common_prompt)
    asyncio.run(collect(current, names, connection, progress=progress))
    print(f"已登记 {len(current.results)}/{len(questions)} 题，请求含中断预留 {current.used} 次。")
    if not current.complete:
        print("额度不足或供应商异常，保留当前批次。")
        return None
    return report.groups(load(args.run))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true", help="调用已配置的真实模型，可能产生费用")
    mode.add_argument("--mock", action="store_true", help="仅用模拟响应")
    mode.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"), help="对比相同题面的两个批次，默认双路")
    parser.add_argument("--run", help="单独使用时只从磁盘复算")
    parser.add_argument("--all-turns", action="store_true", help="覆盖普通局全部 20 手，题数和起点取 20 的倍数")
    parser.add_argument("--league", choices=batch.LEAGUE_START, help="默认年总正式留出，其他赛事单列为跨届补充检验")
    parser.add_argument("--ban-only", action="store_true", help="逐手样本或同题比较仅保留禁用题，原题号不变")
    parser.add_argument("--with-bans", metavar="RUN", help="只读复算，用同题禁用复测和原批次的选人答卷出报告")
    parser.add_argument("--size", type=int, help="抽样小局数，双选默认 30，逐手默认 20")
    parser.add_argument("--offset", type=int, help="跳过多少个已选小局，默认 0")
    parser.add_argument("--arm", choices=batch.LIMITS, help="仅运行或比较指定组，默认采集两组")
    parser.add_argument("--max-calls", type=int, help="真实批次总请求上限，包含已尝试和中断")
    parser.add_argument("--low-effort", action="store_true", help="只在本次真实对照中显式使用低推理强度")
    parser.add_argument("--common-prompt", action="store_true", help="仅本次真实评审改用通用提示词与自由短评结构")
    parser.add_argument("--check", action="store_true", help="有题目或角色未交付时以非零状态退出")
    args = parser.parse_args(argv)
    if (args.live or args.mock) and not args.run:
        parser.error("采集必须指定 --run")
    if args.live and (args.max_calls or 0) <= 0:
        parser.error("真实采集必须指定正数 --max-calls")
    if not args.live and args.max_calls is not None:
        parser.error("--max-calls 只用于真实采集")
    if not args.live and args.low_effort:
        parser.error("--low-effort 只用于真实采集")
    if args.common_prompt and (not args.live or args.low_effort):
        parser.error("--common-prompt 仅用于真实采集，不能与 --low-effort 同用")
    if args.check and not args.run:
        parser.error("--check 需要指定 --run")
    if args.compare and args.run:
        parser.error("--compare 和 --run 不能同时指定")
    if args.ban_only and not (args.all_turns or args.compare):
        parser.error("--ban-only 需与 --all-turns 或 --compare 一起使用")
    if args.with_bans and (not args.run or args.live or args.mock or args.compare):
        parser.error("--with-bans 仅可与 --run 只读复算一起使用")
    if args.size is not None and args.size <= 0:
        parser.error("--size 必须为正数")
    if not (args.live or args.mock) and (args.run or args.compare):
        if (args.league or args.all_turns or args.size is not None or args.offset is not None
                or (args.run and args.arm)):
            parser.error("复算请使用已登记的题目和评审组")
    try:
        series = execute(args)
        if series:
            folder = report.write(series, subset="bans" if args.ban_only and args.compare else None)
            print(folder / "report.md")
            if (folder / "paired-usage.md").is_file():
                print("有用量缺报，同题子集见", folder / "paired-usage.md")
        if args.check and (not series or any(not g.row(q).full for g in series for q in g.batch.questions)):
            raise SystemExit(1)
    except (ValidationError, ExceptionGroup):
        parser.error("答卷格式或采集过程异常，请核对本地批次。已经认领的题目不会重发。")
    except (OSError, ValueError, sqlite3.Error, CoachError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
