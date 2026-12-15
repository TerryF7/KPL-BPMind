"""第 18–19 手为同一轮，一份答卷必须包含完整组合。"""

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


def comparison(case, options):
    pool = case.frequency
    top = preferred(pool)
    return int(preferred(after(pool, top)) in options[top]) if options[top] else 0


def grade(tasks, edges, replies):
    rows = []
    for task in tasks:
        case = task.case
        gid = case.game.id
        options = edges[gid]
        reply = replies[key(task)]
        valid = reply.status == "ok" and len(reply.ids) == 2
        completed = int(valid and reply.ids[1] in options[reply.ids[0]])
        rows.append({
            "game": gid, "match": case.game.match, "group": case.game.group, "league": case.league,
            "valid_pair": int(valid), "completed": completed,
            "completed_if_valid": completed if valid else None, "frequency": comparison(case, options),
        })
    return rows


def recorded(tasks, edges, run, *, directory=None):
    return grade(tasks, edges, responses.recorded(tasks, run, directory=directory))
