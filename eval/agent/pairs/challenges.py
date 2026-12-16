"""在赛前冻结的候选上注入合成错误，每次只改动一个字段，不调用模型。"""

import json
from collections import Counter
from contextlib import closing

from bpmind.agent.review_validation import RESPONSE_MODELS, RejectedOpinion, verify_opinion
from bpmind.draft.pair_review import prepare_review
from kpl_core import dataset

from ..pair_review import LANES, annual, audit, simulation


def _cases(request, prepared):
    # 对手名单从独立的已确认前缀取，不能从被测输出反推标准答案。
    ctx = request.context
    enemies = [a.hero for a in ctx.history if a.kind == "pick" and a.side != ctx.side]
    own = [a.hero for a in ctx.history if a.kind == "pick" and a.side == ctx.side]
    banned = next(a.hero for a in ctx.history if a.kind == "ban")
    names = {h.id: h.name for h in request.roster}
    if tuple(enemies) != prepared._enemies:
        raise ValueError("预判名单与已确认的对方选人不符")

    for o in prepared.options:
        first, second = o.lanes
        other_lane = next(lane for lane in LANES if lane not in o.lanes)
        base = dict(optionId=o.id, focus=first, risk="侧翼容易失守", response="提前卡住入口")
        refs = [o.id + "_contest"] + ([o.id + "_last"] if ctx.turn == 18 else [])
        lineup = RESPONSE_MODELS["lineup"](**base, refs=[o.id + "_fit"], setup="压住兵线", follow="向前接应")
        enemy = RESPONSE_MODELS["opponent"](**base, refs=refs, enemy=enemies[0], threat="绕侧施压", counter="留控反打")

        # 正例与反例同局、同候选，防止一律拒答也能通过。
        yield "lineup", lineup, None
        yield "opponent", enemy, None
        for obj in (lineup, enemy):
            yield "outside_lane", obj.model_copy(update={"focus": other_lane}), "focus_conflict"
            yield "occupied_lane", obj.model_copy(update={"risk": f"我方{second}仍空"}), "lane_conflict"
            yield "history_claim", obj.model_copy(update={"risk": "同队记录较少"}), "stat_restatement"
            yield "cross_role", obj.model_copy(update={"refs": refs if obj is lineup else lineup.refs}), "invalid_reference"
            if len(prepared.options) > 1:
                other = next(x for x in prepared.options if x.id != o.id)
                wrong = [ref.replace(o.id + "_", other.id + "_", 1) for ref in obj.refs]
                yield "cross_choice", obj.model_copy(update={"refs": wrong}), "invalid_reference"
        yield "candidate_as_enemy", enemy.model_copy(update={"enemy": names[o.hero_ids[0]]}), "unconfirmed_enemy"
        yield "banned_as_enemy", enemy.model_copy(update={"enemy": banned}), "unconfirmed_enemy"
        if own:
            yield "own_as_enemy", enemy.model_copy(update={"enemy": own[0]}), "unconfirmed_enemy"
        yield "passive_threat", enemy.model_copy(update={"threat": "可能遭远程消耗"}), "passive_threat"
        yield "wrong_perspective", enemy.model_copy(update={"counter": "对方先清线"}), "actor_conflict"
        if ctx.turn == 18:
            yield "missing_last", enemy.model_copy(update={"refs": refs[:1]}), "missing_reference"
            yield "late_pick", lineup.model_copy(update={"response": "再选前排"}), "pick_stage"


def exercise(samples):
    seen, rejected, controls = Counter(), Counter(), Counter()
    for request, edges in samples:
        prepared = prepare_review(request)
        audit(request, prepared, edges)
        if not prepared.options:
            continue
        names = [h.name for h in request.roster]
        for label, proposal, expected in _cases(request, prepared):
            role = "lineup" if isinstance(proposal, RESPONSE_MODELS["lineup"]) else "opponent"
            actual = None
            try:
                opinion = verify_opinion(prepared, role, proposal, names)
                if opinion is None or opinion.option_id != proposal.option_id:
                    raise ValueError("合成评审未返回指定组合")
                if expected is None:
                    option = next(o for o in prepared.options if o.id == proposal.option_id)
                    first, second = option.lanes
                    action = (f"{first}压住兵线，{second}向前接应" if role == "lineup"
                              else f"对方{proposal.enemy}可能绕侧施压，我方{first}留控反打")
                    if opinion.judgment != action or opinion.refs != proposal.refs:
                        raise ValueError("合成评审的动作执行者或引用与原始判断不同")
            except RejectedOpinion as exc:
                actual = str(exc)
            if actual != expected:
                raise ValueError(f"第 {request.context.turn} 手 {label} 预期 {expected}，实际 {actual}")
            if expected:
                rejected[label] += 1
            else:
                controls[role] += 1
            seen[request.context.turn] += 1
    if not controls or not rejected:
        raise ValueError("没有可用正反例")
    return dict(checked_by_turn=dict(seen), accepted=dict(controls), rejected=dict(rejected))


def main():
    cache = dataset.RELEASE / dataset.ASSET
    dataset.check(cache)
    with closing(dataset.connect(cache)) as db:
        results = {"method": "真实和模拟前缀上的合成正反例，无模型调用",
                   "annual": exercise(annual(db)), "simulated": exercise(simulation(db))}
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
