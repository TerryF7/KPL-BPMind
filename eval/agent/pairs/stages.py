"""按普通局手序核验赛前候选。执行此模块只读本地发布库，不调用模型。"""

import json
from collections import Counter
from contextlib import closing

from bpmind.draft.decision import decision
from bpmind.draft.pair_review import prepare_review, review_route
from bpmind.schemas import Action, Context, DraftReviewRequest
from kpl_core import dataset
from kpl_core.rules import TURNS, WINDOWS, blocked_by_pick

from ..pair_review import annual, audit

STARTS = tuple(w[0] for w in WINDOWS)
BAN_TURNS = frozenset(i for i, (_, kind) in enumerate(TURNS, 1) if kind == "ban")
CONTINUATIONS = tuple(w[1] for w in WINDOWS if len(w) == 2)
PHASES = {
    "首轮禁用": (1, 2, 3, 4),
    "首轮单选": (5, 10),
    "首轮连选": (6, 8),
    "二轮禁用": (11, 12, 13, 14, 15, 16),
    "红方第四选": (17,),
    "蓝方连选": (18,),
    "红方末选": (20,),
    "模拟连选补位": CONTINUATIONS,
}


def continuation(request: DraftReviewRequest) -> DraftReviewRequest | None:
    """只取本地首组首位作假设，既不读真实组合，也不改变下个真实窗口的历史。"""
    ctx = request.context
    if ctx.turn + 1 not in CONTINUATIONS:
        raise ValueError("只有连选首手才能推演补位")
    plan = decision(ctx)
    if not plan.options:
        return None
    hid = plan.options[0].hero_ids[0]
    hero = next(h for h in ctx.legal_heroes if h.id == hid)
    pick = Action(side=ctx.side, kind="pick", heroId=hid, hero=hero.name, lanes=hero.lanes)
    blocked = blocked_by_pick(hid)
    position = Context.model_validate({
        **ctx.model_dump(by_alias=True), "turn": ctx.turn + 1, "phase": "模拟连选补位",
        "history": [*ctx.history, pick], "legalHeroes": [h for h in ctx.legal_heroes if h.id not in blocked],
        "sharedPickIds": None if ctx.shared_pick_ids is None else [h for h in ctx.shared_pick_ids if h not in blocked],
    })
    position._lane_sample = ctx.lane_sample
    return request.model_copy(update={"context": position})


def coverage(db):
    counts = {turn: Counter() for turns in PHASES.values() for turn in turns}

    def visit(turn, request):
        row = counts[turn]
        row["positions"] += 1
        if request is None:
            row["no_prefix"] += 1
            return
        prepared = prepare_review(request)
        audit(request, prepared)
        row["options"] += len(prepared.options)
        row[review_route(turn, "adaptive", prepared).execution] += 1

    for request, _ in annual(db, all_turns=True):
        turn = request.context.turn
        visit(turn, request)
        if turn + 1 in CONTINUATIONS:
            visit(turn + 1, continuation(request))
    return counts


if __name__ == "__main__":
    asset = dataset.RELEASE / dataset.ASSET
    dataset.check(asset)
    with closing(dataset.connect(asset)) as db:
        print(json.dumps(coverage(db), sort_keys=True, indent=2))
