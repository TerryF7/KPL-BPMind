"""以工作台两次相邻的单手推荐评估蓝方连续双选。"""

from collections import Counter
from dataclasses import replace

from bpmind.schemas import Action, Context

from .options import after, pairs, preferred
from .scenarios import Task, scenarios
from eval.recommendations import responses
from eval.recommendations.responses import key


def plans(db, split):
    tasks, edges, excluded = [], {}, Counter()
    for case in scenarios(db, split, turn=18):
        options = pairs(case.context, "blue")
        if options is None:
            excluded["missing_or_conflict"] += 1
        elif not any(options.values()) or all(options.values()):
            excluded["no_contrast"] += 1
        else:
            tasks.append(Task("blue_18", case))
            edges[case.game.id] = options
    return tasks, edges, dict(excluded)


def follow_up(task, first):
    case = task.case
    ctx = case.context
    if ctx.turn != 18 or ctx.side != "blue" or ctx.kind != "pick" or first not in case.frequency:
        raise ValueError("不是可执行的蓝方双选首手")
    hero = next(h for h in ctx.legal_heroes if h.id == first)
    action = Action(side="blue", kind="pick", heroId=hero.id, hero=hero.name, roles=hero.roles, lanes=hero.lanes)
    remaining = after(case.frequency, first)
    next_context = Context.model_validate({
        **ctx.model_dump(by_alias=True), "turn": 19, "history": ctx.history + [action],
        "legalHeroes": [h for h in ctx.legal_heroes if h.id in remaining],
    })
    return Task("blue_19", replace(case, context=next_context, frequency=remaining))


def next_tasks(tasks, edges, replies):
    result = {}
    for task in tasks:
        gid = task.case.game.id
        answer = replies[key(task)]
        if answer.status == "ok" and edges[gid][answer.ids[0]]:
            result[gid] = follow_up(task, answer.ids[0])
    return result


def comparison(case, options):
    pool = case.frequency
    top = preferred(pool)
    return int(preferred(after(pool, top)) in options[top]) if options[top] else 0


def grade(tasks, edges, first, second):
    rows = []
    following = next_tasks(tasks, edges, first)
    for task in tasks:
        case = task.case
        gid = case.game.id
        options = edges[gid]
        frequency = comparison(case, options)
        a = first[key(task)]
        b = second[key(following[gid])] if gid in following else None
        both = bool(b and b.status == "ok")
        completed = int(both and b.ids[0] in options[a.ids[0]])
        rows.append({
            "game": gid, "match": case.game.match, "group": case.game.group, "league": case.league,
            "valid_18": int(a.status == "ok"), "viable_18": int(gid in following),
            "valid_19_if_viable": int(both) if b else None,
            "completed": completed, "completed_if_both_valid": completed if both else None,
            "frequency": frequency,
        })
    return rows


def recorded(tasks, edges, run, *, directory=None):
    model, first = responses.read_batch(tasks, responses.journal_path(f"{run}-18", directory))
    follow = next_tasks(tasks, edges, first)
    second = {}
    if follow:
        path = responses.journal_path(f"{run}-19", directory)
        _, second = responses.read_batch(follow.values(), path, expected_model=model)
    return grade(tasks, edges, first, second)


async def collect(tasks, edges, run, *, live=False, limit=None, jobs=4):
    """先补齐第 18 手，再按实际首选生成第 19 手。两阶段共用本次调用限额。"""
    paths = [responses.journal_path(f"{run}-{turn}") for turn in (18, 19)]
    info, first = await responses.collect(tasks, paths[0], live=live, limit=limit, jobs=jobs)
    calls = {"18": info}
    if limit is not None:
        limit -= info["new"]
    if len(first) < len(tasks) or limit == 0:
        return calls
    follow = next_tasks(tasks, edges, first)
    if follow:
        calls["19"], _ = await responses.collect(follow.values(), paths[1], live=live, jobs=jobs,
                                                  limit=limit, expected_model=info["model"])
    return calls
