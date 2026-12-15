"""红方末选的原题、候选逆序与换位对照。"""

from collections import defaultdict
from dataclasses import replace

from kpl_core.rules import blocked_by_pick

from .options import finishers, preferred
from .scenarios import Task, scenarios
from eval.recommendations.responses import key


def reverse(case):
    ctx = case.context
    return replace(case, context=ctx.model_copy(update={"legal_heroes": ctx.legal_heroes[::-1]}))


def _switch(case, first):
    """蓝禁和红选都排除红方此前已选。跳过多形态，交换后两题候选完全一致。"""
    context = case.context
    for i, ban in enumerate(context.history):
        if ban.side != "blue" or ban.kind != "ban" or not ban.lanes:
            continue
        if len(blocked_by_pick(ban.hero_id)) > 1:
            continue
        for j, pick in enumerate(context.history):
            if pick.side != "red" or pick.kind != "pick" or len(blocked_by_pick(pick.hero_id)) > 1:
                continue
            history = context.history.copy()
            for slot, source in [(i, pick), (j, ban)]:
                history[slot] = history[slot].model_copy(update={
                    "hero_id": source.hero_id, "hero": source.hero, "roles": source.roles, "lanes": source.lanes,
                })
            changed = context.model_copy(update={"history": history})
            second = finishers(changed)
            if second and len(second) >= 3 and not second.intersection(first):
                return replace(case, context=changed)
    return None


def experiments(db, split):
    tasks, excluded = [], {}
    for case in scenarios(db, split):
        possible = finishers(case.context)
        if possible is None or len(possible) < 3 or len(possible) == len(case.frequency):
            excluded[case.game.id] = "missing_or_conflict" if possible is None else "no_contrast"
            continue
        tasks.extend([Task("original", case), Task("reverse", reverse(case))])
        changed = _switch(case, possible)
        if changed is not None:
            tasks.append(Task("switch", changed))
    return tasks, excluded


def grade(tasks, replies):
    """对每个原局计一次，成对任务的分母只由预先确定的题目产生。"""
    groups = defaultdict(dict)
    for task in tasks:
        case = task.case
        reply = replies[key(task)]
        valid = reply.status == "ok"
        pool = case.frequency
        possible = finishers(case.context)
        popular = preferred(pool)
        first = reply.ids[0] if valid else None
        groups[case.game.id][task.label] = {
            "match": case.game.match, "group": case.game.group, "league": case.league,
            "valid": int(valid), "choice": first, "first": int(first in possible),
            "frequency": int(popular in possible),
        }

    rows = []
    for gid, variants in groups.items():
        base, reverse = variants["original"], variants["reverse"]
        switch = variants.get("switch")
        joint = base["first"] * switch["first"] if switch else None
        rows.append({
            "game": gid, **base,
            "first_if_valid": base["first"] if base["valid"] else None,
            "reverse_both": base["first"] * reverse["first"],
            "same_id_if_valid": (int(base["choice"] == reverse["choice"])
                                 if base["valid"] and reverse["valid"] else None),
            "switch_valid": bool(switch and base["valid"] and switch["valid"]),
            "switch_both": joint,
        })
    return rows
