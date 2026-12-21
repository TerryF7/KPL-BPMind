"""预览、离线回归、限额采集、离线复算与配对比较。"""

import argparse
import asyncio
import sqlite3

from pydantic import ValidationError

from bpmind.model.connection import CoachError

from . import cases, records, report
from .compare import compare
from .runner import collect
from .scoring import score
from .tasks import write as write_tasks


def preview(suite):
    print("默认只预览，不读取模型连接或写入答卷。")
    for name in cases.SUITES if suite == "all" else [suite]:
        tasks = cases.load(name, "mock")
        turns = [t for case in tasks for t in case.turns]
        live = [t for t in turns if not t.fault]
        print(f"{report.SUITES[name]}  {len(tasks)} 题 / {len(turns)} 轮，"
              f"真实模式 {len(live)} 轮，最多 {sum(t.max_calls for t in live)} 次模型请求。")


def _scores(tasks, traces):
    return [score(case, obs) for case in tasks for obs in traces[case.id]]


def _load(run):
    with records.lock(run):
        manifest = records.read_manifest(run)
        tasks = cases.load(manifest.suite, manifest.mode)
        return manifest, tasks, records.read(manifest, tasks)


def rescore(run):
    manifest, tasks, traces = _load(run)
    return manifest, _scores(tasks, traces)


def execute(args):
    if args.compare:
        print(compare(*rescore(args.compare[0]), *rescore(args.compare[1])))
        return
    if not args.run:
        preview(args.suite or "all")
        return
    records.directory(args.run)
    if args.mock or args.live:
        suite = args.suite or "all"
        tasks = cases.load(suite, "live" if args.live else "mock")
        connection = None
        if args.live:
            from bpmind.model import store
            connection = store.current().connection
        current = records.manifest(args.run, suite, tasks, connection, args.max_calls)
        manifest, traces, spent = asyncio.run(collect(current, tasks, connection))
        print(f"已记录 {len(traces)}/{len(tasks)} 题，累计请求（含中断预留）{spent} 次。")
        if len(traces) < len(tasks):
            print("剩余额度不足以完成下一题，保留本批次。")
            if args.check:
                raise SystemExit(1)
            return
    else:
        manifest, tasks, traces = _load(args.run)
    rows = _scores(tasks, traces)
    path = records.directory(args.run, reports=True)
    report.write(path, manifest, rows)
    write_tasks(path, manifest, tasks, traces, rows)
    print(f"共 {len(rows)} 轮，{sum(bool(row.failures) for row in rows)} 轮未通过。报告见 {path / 'report.md'}")
    if args.check and any(row.failures for row in rows):
        raise SystemExit(1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--mock", action="store_true", help="只模拟模型响应，运行实际咨询链路")
    mode.add_argument("--live", action="store_true", help="调用真实模型，可能产生费用")
    mode.add_argument("--compare", nargs=2, metavar=("A", "B"), help="配对比较两个完整批次")
    parser.add_argument("--run", help="批次名。单独传入时离线复算")
    parser.add_argument("--suite", choices=("all", *cases.AVAILABLE_SUITES),
                        help="默认 all 为固定回归集，多样化问答单独选择 diverse")
    parser.add_argument("--max-calls", type=int, help="真实批次累计模型请求数上限，续跑含已使用的额度")
    parser.add_argument("--check", action="store_true", help="未完成批次或有未通过的检查时以非零状态退出")
    args = parser.parse_args(argv)
    if args.compare and (args.run or args.suite):
        parser.error("--compare 不能同时指定 --run 或 --suite")
    if args.check and not args.run:
        parser.error("--check 需要指定 --run")
    if args.live and (args.max_calls or 0) < 1:
        parser.error("--live 必须指定正数 --max-calls")
    if not args.live and args.max_calls is not None:
        parser.error("--max-calls 仅用于真实采集")
    if (args.live or args.mock) and not args.run:
        parser.error("采集必须指定 --run")
    if args.run and args.suite and not (args.live or args.mock):
        parser.error("离线复算按清单选择题组，请省略 --suite")
    try:
        execute(args)
    except ValidationError:
        parser.error("评估数据或记录格式不符合协议")
    except (CoachError, ValueError, OSError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
