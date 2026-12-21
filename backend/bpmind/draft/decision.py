"""本手、连选与咨询共享同一个可复核的排序。分路是推荐门槛，不改变规则合法池。"""

import json
from functools import lru_cache

from pydantic import Field, PrivateAttr

from ..history.advice import HALF_LIFE, season_for
from ..history.temporal import label
from ..schemas import Context, HeroId, Lane, WireModel
from ..tools.preference import enabled, preference
from .lanes import Gaps, double_pick, lineup_note, recommendation_gaps
from .late import fill_history, prior_for
from .scoring import Candidate, Ranking


class Option(WireModel):
    hero_ids: list[HeroId]
    lanes: list[Lane]
    title: str
    reason: str
    evidence: str = ""
    risk: str
    response: str
    _assumption: str = PrivateAttr(default="")

    def explanation(self, reason: str | None = None) -> str:
        why = reason or self.reason
        return why + "\n事实依据 · " + self.evidence if self.evidence else why


class Plan(WireModel):
    shortlist: list[HeroId]
    options: list[Option]
    source: str
    contested_ids: list[HeroId] = Field(default_factory=list)
    ban_target_gaps: list[list[Lane]] | None = None

    def render(self):
        if not self.options:
            return self.source
        first = self.options[0]
        lines = [first.title, first.explanation(), "风险 · " + first.risk, "应对 · " + first.response]
        if len(self.options) > 1:
            lines.append("备选 · " + " / ".join(o.title for o in self.options[1:3]))
        return "\n".join([*lines, self.source])


def decision(position: Context, include_choice: bool | None = None) -> Plan:
    # 私有分路样本也进缓存键。战队、决策日、已选阵容或合法池变化时均重新计算。
    result = _cached(position.model_dump_json(by_alias=True), json.dumps(position.lane_sample),
                     enabled() if include_choice is None else include_choice)
    return result.model_copy(deep=True)


@lru_cache(maxsize=64)
def _cached(context: str, sample: str, use_choice: bool) -> Plan:
    position = Context.model_validate_json(context)
    position._lane_sample = json.loads(sample)
    return _rank(position, use_choice)


def _tradeoff(position, can_reserve, shared):
    if position.kind == "ban":
        if can_reserve and shared:
            return (f"我方先选，禁掉{shared}也会放弃留抢机会",
                    "若准备留抢，先比较其他禁位，选人前再确认目标未被对方禁用")
        return ("对方仍可能转选同路替代英雄",
                "留意对方同路备选，选人前重新核对可选池" if can_reserve else
                "对方先选，优先封锁难以交换的目标，并准备同路替代方案")

    risk = "对方仍可通过后选英雄限制我方阵容"
    if position.turn == 20:
        risk = "补齐分路仍可能缺少开团或保护手段"
        response = "锁阵后核对五路分工和团战保护目标"
    elif position.turn in (18, 19):
        response = "蓝方锁阵前核对红方末选可能针对的短板，提前分配开团与保护任务"
    elif position.turn == 17:
        response = "为末选保留反制空间，等蓝方双选后核对阵容短板"
    elif position.turn == 10:
        response = "进入二轮禁用前先锁定难替代的位置，为剩余两路各留备选"
    elif double_pick(position):
        response = "核对两人的同队记录，检查开团、接控和保护能否衔接"
    elif position.turn == 5:
        response = "比较对方双选能换回的价值，下一轮优先核对己方搭档"
    else:
        response = "若对方针对该路，下一手优先核对保护和补位选择"
    return risk, response


def _frequency(label, chosen, available):
    if available < 1:
        return f"{label}加权机会不足 1 次"
    return f"{label}加权频率 {chosen / available:.1%}（加权机会 {available:g}）"


def _reason(position, lanes, shared, ban_signals):
    """只解释当前可行的禁选取舍，历史数字单列，不据此断言克制。"""
    if position.kind == "ban":
        if ban_signals:
            return "这一禁可以" + "，同时".join(ban_signals) + "。"
        if shared:
            return f"如果我方不准备抢{shared}，可以先禁掉，避免对方用来补{lanes[0]}。"
        return f"禁掉后，对方在{lanes[0]}就少了一个选择。"
    slots = "和".join(lanes)
    if position.turn >= 18:
        why = f"补上{slots}，正好凑齐五路"
    elif len(lanes) == 2:
        why = f"同时补上{slots}，两人分路不冲突"
    elif position.turn in (7, 9):
        why = f"补上{slots}，与刚选的{position.history[-1].hero}分路不冲突"
    else:
        why = f"先补上{slots}，留出其他位置应对对方后续选人"
    if shared:
        why += f"。对方也能用{shared}补位，可考虑以抢代禁"
    return why + "。"


def _relations(ranking: Ranking, candidate: Candidate, names: dict[str, str]) -> tuple[list[str], list[str]]:
    """禁用理由只引用评分选中的搭档或保护对象。出场和交手使用原始局数。"""
    data = ranking.data
    reasons, facts = [], []
    if not data or not data.mass:
        return reasons, facts
    if ranking.picking:
        if ranking.double and all(h in ranking.rows for h in candidate.ids):
            pair = tuple(sorted(candidate.ids))
            games = data.double_games[ranking.double.window, pair]
            turn = ranking.position.turn
            facts.append(f"{names[pair[0]]}与{names[pair[1]]}在第 {turn}–{turn + 1} 手一起选出 {games} 局")
            if ranking.double.share:
                count = data.team_pair_games[ranking.team, pair]
                facts.append(f"{data.teams[ranking.team]}在参考期内同一局使用这两人 {count} 次")
        ally, foe = ranking.pick_links(candidate.ids)
        if ally and data.together[ally]:
            facts.append(f"{names[ally[0]]}与{names[ally[1]]}同队 {data.together[ally]} 局")
        if foe and data.meetings[foe]:
            facts.append(f"{names[foe[0]]}后选对阵{names[foe[1]]} {data.meetings[foe]} 局 {data.victories[foe]} 胜")
    elif candidate.partner or candidate.protected:
        hero, lane = candidate.ids[0], candidate.lanes[0]
        stats = data.by_lane[hero, lane]
        if partner := candidate.partner:
            reasons.append(f"拆散对方{names[partner]}和{names[hero]}的组合")
            facts.append(f"{names[hero]}走{lane}时与对方{names[partner]}同队 "
                         f"{stats.together[partner]} 局，加权共现高于独立基准")
        if target := candidate.protected:
            reasons.append(f"保护我方{names[target]}")
            facts.append(f"{names[hero]}走{lane}，后选对阵{names[target]} "
                         f"{stats.meetings[target]} 局 {stats.victories[target]} 胜，仅作反制线索")
    return reasons, facts


def _hero_evidence(ranking: Ranking, hero: str, lane: str, name: str) -> list[str]:
    counts = (ranking.position.lane_sample or {}).get("counts", {}).get(hero, {})
    row = ranking.rows.get(hero, {})
    facts = []
    if counts and counts[lane] != row.get("picks"):
        role = "主分路" if lane == next(iter(counts)) else "次分路"
        facts.append(f"{name}{role}{lane} {counts[lane]} 局")
    if "bpRate" in row:
        facts.append(f"{name}参考期 BP 率 {row['bpRate']:.1%}，出场 {row['picks']} 局，"
                     f"近期加权 BP 率 {row['weightedBpRate']:.1%}")
    if (note := label(row)):
        facts.append(("选用" if ranking.picking else "禁用") + note)
    if "weightedChosen" in row:
        facts.append(_frequency("同轮选用" if ranking.picking else "同轮禁用",
                                row["weightedChosen"], row["weightedAvailable"]))
    elif "role" in row:
        facts.append(f"{name}同轮分路偏好 {row['role']:.4f}")
    if ranking.mastery[hero, lane]:
        facts.append(f"{ranking.data.teams[ranking.team]}有该分路使用记录")
    return facts


def _describe(ranking: Ranking, candidate: Candidate, names: dict[str, str], gaps: Gaps) -> Option:
    position = ranking.position
    signals, facts = _relations(ranking, candidate, names)
    if ranking.targeted_ban:
        target = ("对方按常用分路尚缺" + "、".join(gaps[0]) if len(gaps) == 1
                  else f"缺少分路次数，需核实对方是否还缺{candidate.lanes[0]}")
        facts.insert(0, target)

    # 组合评分按原始顺序计算，展示时把个人偏好更高的候选放在前面。
    ordered = sorted(zip(candidate.ids, candidate.lanes, strict=True), key=lambda pair: -ranking.strength(*pair))
    ids = [hero for hero, _ in ordered]
    lanes = [lane for _, lane in ordered]
    labels = [f"{names[h]}（{lane}）" for h, lane in ordered]
    shared = "、".join(names[h] for h in ids if h in ranking.disputed)
    basis = []
    for hero, lane in ordered:
        basis.extend(_hero_evidence(ranking, hero, lane, names[hero]))
    if not ranking.picking and (not ranking.can_reserve or shared):
        row = ranking.rows.get(ids[0], {})
        if row.get("nextPickAvailable"):
            label = "蓝方一抢" if position.turn <= 4 else "红方二轮首选"
            basis.append(_frequency(label, row["nextPickChosen"], row["nextPickAvailable"]))
    if basis:
        facts.append("，".join(basis))
    risk, response = _tradeoff(position, ranking.can_reserve, shared)
    option = Option(heroIds=ids, lanes=lanes, title=("选用 " if ranking.picking else "禁用 ") + " + ".join(labels),
                    reason=_reason(position, lanes, shared, signals), evidence="。".join(facts) + "。" if facts else "",
                    risk=risk + "。", response=response + "。")
    if note := lineup_note(position, lanes):
        option._assumption = f"\n补位前提 · {note}。"
        option.reason += option._assumption
    return option


def _source(position: Context, choices: dict | None) -> str:
    source = position.lane_source
    prior = prior_for(position)
    if prior:
        source += "当年样本较少，缺失分路最多回溯 365 天。"
    if not choices:
        return source + "未使用职业选择偏好，排序仅供补位参考。"
    decay = f"，按 {HALF_LIFE} 天半衰期加权" if choices.get("halfLifeDays") else ""
    if "seasonGames" not in choices:
        return source + f"职业偏好取自{choices['league']} {choices['games']} 局{decay}。"
    if (position.lane_sample and position.lane_sample["league"] != "rolling"
            and position.lane_sample["games"] == choices["seasonGames"] and not prior):
        source = ""
    return source + (f"{choices['start']} 至 {choices['before']} 前共 {choices['seasonGames']} 局普通局，"
                     f"其中 {choices['games']} 局可核对同轮机会{decay}。")


def _rank(position: Context, use_choice: bool) -> Plan:
    position = fill_history(position)
    picking = position.kind == "pick"
    side = position.side if picking else ("red" if position.side == "blue" else "blue")
    gaps = recommendation_gaps(position, side)
    if isinstance(gaps, str):
        return Plan(shortlist=[], options=[], source=f"本轮暂无推荐。{'己' if picking else '对'}方{gaps}。")

    choices = preference(position, limit=None) if use_choice else None
    ranking = Ranking(position, side, season_for(position.bp_reference), choices)
    pair = double_pick(position)
    ranked = ranking.best(gaps, 3 if pair else 5)
    if not ranked:
        reason = "无可同时分配到两个空位的组合" if pair else "没有可核对分路且适配空位的英雄"
        return Plan(shortlist=[], options=[], source=f"本轮暂无推荐。{reason}。{position.lane_source}")

    names = {a.hero_id: a.hero for a in position.history}
    names.update({h.id: h.name for h in position.legal_heroes})
    options = [_describe(ranking, candidate, names, gaps) for candidate in ranked]
    shortlist = list(dict.fromkeys(h for option in options for h in option.hero_ids))
    return Plan(shortlist=shortlist, options=options, source=_source(position, choices),
                contestedIds=[h for h in shortlist if h in ranking.disputed],
                banTargetGaps=[list(gap) for gap in gaps] if ranking.targeted_ban else None)
