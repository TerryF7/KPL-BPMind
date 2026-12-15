"""生成一组模拟题。只有指定 --live 才调用本机模型并保存答卷，可能产生费用。"""

import argparse
import asyncio
import json
from contextlib import closing

from kpl_core.dataset import connect

from . import TASKS, TITLES
from .bp import ban_probabilities
from .datasets import audit
from .datasets.cohorts import cohorts
from .recommendations import double, endgame, evidence, pick, responses


def plan(db, split, name):
    audit.verify_evidence(db, cohorts(db, split))
    if name == "double":
        tasks, edges, _ = double.plans(db, split)
        return tasks, responses.Workbench, edges
    if name == "pick":
        return pick.experiments(db, split)[0], responses.Workbench, None
    if name == "evidence":
        return evidence.questions(db, split)[0], evidence.EvidenceProtocol, None
    if name == "ban_probabilities":
        return ban_probabilities.plans(db, split)[0], ban_probabilities.Protocol, None
    turn = {"ban": 16, "reserve": 17}[name]
    return endgame.tasks(endgame.boards(db, split, turn)), responses.Workbench, None


async def collect(args):
    with closing(connect()) as db:
        tasks, protocol, edges = plan(db, args.split, args.task)
    result = {"split": args.split, "task": args.task, "planned": len(tasks)}
    if not args.live:
        return result
    if edges is not None:
        result["calls"] = await double.collect(tasks, edges, args.run, live=True, limit=args.limit, jobs=args.jobs)
    else:
        result["calls"], _ = await responses.collect(
            tasks, responses.journal_path(args.run), live=True, limit=args.limit, jobs=args.jobs, protocol=protocol)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("task", choices=[name.replace("_", "-") for name in TASKS])
    parser.add_argument("--split", choices=TITLES, default="development")
    parser.add_argument("--run", help="新答卷或待补齐答卷的批次名")
    parser.add_argument("--live", action="store_true", help="调用模型。省略时只查看题数，不读写答卷")
    parser.add_argument("--limit", type=int, help="本次最多新增多少次调用，双选两手合计")
    parser.add_argument("--jobs", type=int, default=4, choices=range(1, 9))
    args = parser.parse_args()
    if args.live and not args.run:
        parser.error("--live 需要指定 --run")
    if not args.live and (args.run is not None or args.limit is not None):
        parser.error("仅在 --live 下使用 --run 和 --limit。离线复算请用 python -m eval")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit 需为正整数")
    args.task = args.task.replace("-", "_")
    try:
        result = asyncio.run(collect(args))
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
