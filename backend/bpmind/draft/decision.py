"""本手、连选与咨询共享同一个可复核的排序。分路是推荐门槛，不改变规则合法池。"""

import json
import math
import sqlite3
from collections import Counter
from functools import lru_cache
from heapq import nsmallest
from itertools import combinations, product

from kpl_core.rules import TURNS, WINDOWS
from pydantic import Field

from ..history.advice import HALF_LIFE, Season, season
from ..schemas import Context, HeroId, Lane, WireModel
from ..tools.preference import enabled, preference
from .lanes import contested, double_pick, fitted_options, recommendation_gaps


class Option(WireModel):
    hero_ids: list[HeroId]
    lanes: list[Lane]
    title: str
    reason: str
    evidence: str = ""
    risk: str
    response: str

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


def next_pick_side(position: Context):
    # 连选只判断整轮结束后的选人权，第 10 手之后隔着第二轮 Ban。
    end = next(window[-1] for window in WINDOWS if position.turn in window)
    return next(("blue" if camp == 1 else "red" for camp, kind in TURNS[end:] if kind == "pick"), None)


def _heat(row, picking):
    # 区分高禁低选与实际频繁登场。沿用同轮偏好的 12 局平滑量，少量出场不放大。
    picks = row.get("picks", 0)
    bp = row.get("weightedBpRate", 0)
    if not picking:
        samples = picks + row.get("bans", 0)
        return bp * samples / (samples + 12)
    return bp + row.get("weightedPickRate", 0) * picks / (picks + 12)


def _ban_signals(data: Season, hero, lane, opponents, own, names):
    """只在候选能补的那一路找最有依据的搭档和反制线索，不能反向引用。"""
    stats = data.by_lane.get((hero, lane))
    if not stats:
        return 0, 0, []

    def lift(partner):
        expected = stats.picks * data.picks[partner] / (2 * data.mass)
        return (stats.allies[partner] - expected) / (stats.allies[partner] + expected + 8)

    def edge(target):
        return (2 * stats.wins[target] - stats.versus[target]) / (stats.versus[target] + 12)

    info = []
    partner = max((p for p in opponents if stats.together[p] >= 5 and lift(p) > 0),
                  key=lift, default=None)
    if partner:
        info.append((f"拆散对方{names[partner]}和{names[hero]}的组合",
                     f"{names[hero]}走{lane}时与对方{names[partner]}同队 "
                     f"{stats.together[partner]} 局，加权共现高于独立基准"))
    target = max((p for p in own if stats.meetings[p] >= 5 and 2 * stats.victories[p] > stats.meetings[p]
                  and edge(p) > 0), key=edge, default=None)
    if target:
        info.append((f"保护我方{names[target]}",
                     f"{names[hero]}走{lane}，后选对阵{names[target]} "
                     f"{stats.meetings[target]} 局 {stats.victories[target]} 胜，仅作反制线索"))
    return lift(partner) if partner else 0, edge(target) if target else 0, info


def _lift(data, key):
    expected = data.picks[key[0]] * data.picks[key[1]] / (2 * data.mass)
    return (data.allies[key] - expected) / (data.allies[key] + expected + 8)


def _pick_scorer(data, heroes, friendly, enemy):
    # 同一局面中，候选与已选英雄的关系只算一次。双选另计两名候选间的共现。
    def edge(key):
        return (2 * data.wins[key] - data.versus[key]) / (data.versus[key] + 12)

    allies = {h: tuple(_lift(data, tuple(sorted((h, p)))) for p in friendly) for h in heroes}
    foes = {h: tuple(edge((h, p)) for p in enemy) for h in heroes}

    def score(ids):
        synergy, counter = allies[ids[0]], foes[ids[0]]
        if len(ids) == 2:
            synergy += allies[ids[1]] + (_lift(data, tuple(sorted(ids))),)
            counter += foes[ids[1]]
        ally = sum(synergy) / len(synergy) if synergy else 0
        vs = sum(counter) / len(counter) if counter else 0
        return .08 * ally + .06 * vs

    return score


def _pick_evidence(data, ids, friendly, enemy, names):
    """只为入选方案查找展示用的同队和后选交手记录。"""
    allies = [tuple(sorted(p)) for p in [*product(ids, friendly), *combinations(ids, 2)]]
    foes = list(product(ids, enemy))
    info = []
    if allies:
        key = max(allies, key=lambda p: abs(_lift(data, p)))
        if data.together[key]:
            info.append(f"{names[key[0]]}与{names[key[1]]}同队 {data.together[key]} 局")
    if foes:
        key = max(foes, key=lambda p: data.versus[p])
        if data.meetings[key]:
            info.append(f"{names[key[0]]}后选对阵{names[key[1]]} {data.meetings[key]} 局 {data.victories[key]} 胜")
    return info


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
            return "这一禁可以" + "，同时".join(why for why, _ in ban_signals) + "。"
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


def _rank(position, use_choice):
    picking = position.kind == "pick"
    side = position.side if picking else ("red" if position.side == "blue" else "blue")
    gaps = recommendation_gaps(position, side)
    if isinstance(gaps, str):
        return Plan(shortlist=[], options=[], source=f"本轮暂无推荐。{'己' if picking else '对'}方{gaps}。")
    pair = double_pick(position)
    targeted_ban = not picking and position.turn > 10
    next_pick = next_pick_side(position)
    can_reserve = not picking and next_pick == position.side
    can_deny = picking and next_pick is not None and next_pick != position.side
    disputed = contested(position) if can_reserve or can_deny else set()
    counts = (position.lane_sample or {}).get("counts", {})
    heroes = [h for h in position.legal_heroes if h.lanes]
    choices = preference(position, limit=None) if use_choice else None
    rows = {row["heroId"]: row for row in choices["rows"]} if choices else {}
    data = None
    ref = position.bp_reference
    if ref and not (ref.start or ref.before or ref.league_id or ref.match_ids):
        try:
            data = season(ref.cutoff)
        except (ImportError, OSError, sqlite3.Error, ValueError, KeyError):
            pass
    team = position.blue_team_id if side == "blue" else position.red_team_id
    mastery = Counter()
    if data and team:
        for (h, lane, _), value in data.mastery.get(team, {}).items():
            mastery[h, lane] += value

    friendly = [a.hero_id for a in position.history if a.kind == "pick" and a.side == side]
    enemy = [a.hero_id for a in position.history if a.kind == "pick" and a.side != side]
    names = {a.hero_id: a.hero for a in position.history}
    names.update({h.id: h.name for h in heroes})

    strengths = {}
    for hero in heroes:
        row = rows.get(hero.id, {})
        prior = row.get("role", row.get("turn", .00001 if choices else 1))
        heat = _heat(row, picking)
        # 热度修正同轮偏好，不把高禁用率直接换成选用概率。先选方可为争抢保留禁位。
        multiplier = 1 + heat if position.turn <= 10 else 1
        if not picking:
            # 看实际放出后被首选的频率。常被禁不等于值得我方留抢。
            priority = row.get("nextPickChosen", 0) / (row.get("nextPickAvailable", 0) + 12)
            if not can_reserve:
                multiplier *= 1 + .1 * priority
            elif hero.id in disputed:
                multiplier *= 1 - .1 * priority
        elif hero.id in disputed:
            multiplier *= 1 + .1 * heat
        strengths[hero.id] = prior * multiplier

    pick_score = _pick_scorer(data, strengths, friendly, enemy) if picking and data and data.mass else None
    familiarity = {key: value / (value + 6) for key, value in mastery.items()}

    def scored_options():
        for assignment, fit in fitted_options(position, gaps):
            ids = tuple(h.id for h, _ in assignment)
            lanes = tuple(lane for _, lane in assignment)
            relations, info = 0, []
            if pick_score:
                relations = pick_score(ids)
            elif targeted_ban and data and data.mass:
                # 禁用时按对方的视角构造 friendly 和 enemy。
                ally, vs, info = _ban_signals(data, ids[0], lanes[0], friendly, enemy, names)
                relations = .2 * (ally + vs)
            known = sum(familiarity.get(key, 0) for key in zip(ids, lanes)) / len(ids)
            base = math.prod(strengths[h] for h in ids) ** (1 / len(ids))
            yield base * fit * (1 + relations + .05 * known), ids, lanes, info

    ranked = nsmallest(3 if pair else 5, scored_options(), key=lambda item: (-item[0], item[1]))
    if not ranked:
        reason = "无可同时分配到两个空位的组合" if pair else "没有可核对分路且适配空位的英雄"
        return Plan(shortlist=[], options=[], source=f"本轮暂无推荐。{reason}。{position.lane_source}")

    options, shortlist = [], []
    for _, ids, lanes, ban_signals in ranked:
        info = (_pick_evidence(data, ids, friendly, enemy, names) if pick_score
                else [fact for _, fact in ban_signals])
        ids_and_lanes = sorted(zip(ids, lanes), key=lambda x: -strengths[x[0]])
        labels, basis = [], []
        if targeted_ban:
            if len(gaps) == 1:
                info.insert(0, "对方按常用分路尚缺" + "、".join(gaps[0]))
            else:
                info.insert(0, f"缺少分路次数，需核实对方是否还缺{lanes[0]}")
        for h, lane in ids_and_lanes:
            labels.append(f"{names[h]}（{lane}）")
            if h in counts and counts[h][lane] != rows.get(h, {}).get("picks"):
                basis.append(f"{names[h]}主分路{lane} {counts[h][lane]} 局")
            if h in rows:
                row = rows[h]
                if "bpRate" in row:
                    basis.append(f"{names[h]}全年 BP 率 {row['bpRate']:.1%}，出场 {row['picks']} 局，"
                                 f"近期加权 BP 率 {row['weightedBpRate']:.1%}")
                if "weightedChosen" in row:
                    basis.append(_frequency("同轮选用" if picking else "同轮禁用",
                                            row["weightedChosen"], row["weightedAvailable"]))
                else:
                    basis.append(f"{names[h]}同轮分路偏好 {row['role']:.4f}")
            if mastery[h, lane]:
                basis.append(f"{data.teams[team]}有该分路使用记录")
        shared = "、".join(names[h] for h, _ in ids_and_lanes if h in disputed)
        if not picking and (not can_reserve or shared) and "nextPickAvailable" in rows.get(ids[0], {}):
            row = rows[ids[0]]
            if row["nextPickAvailable"]:
                side_name = "蓝方一抢" if position.turn <= 4 else "红方二轮首选"
                basis.append(_frequency(side_name, row["nextPickChosen"], row["nextPickAvailable"]))
        risk, response = _tradeoff(position, can_reserve, shared)
        evidence = "。".join(filter(None, ["。".join(info), "，".join(basis)]))
        options.append(Option(heroIds=[h for h, _ in ids_and_lanes], lanes=[lane for _, lane in ids_and_lanes],
                              title=("选用 " if picking else "禁用 ") + " + ".join(labels),
                              reason=_reason(position, [lane for _, lane in ids_and_lanes], shared, ban_signals),
                              evidence=evidence + "。" if evidence else "",
                              risk=risk + "。", response=response + "。"))
        for h, _ in ids_and_lanes:
            if h not in shortlist:
                shortlist.append(h)
    source = position.lane_source
    if choices:
        decay = f"，按 {HALF_LIFE} 天半衰期加权" if choices.get("halfLifeDays") else ""
        if "seasonGames" in choices:
            if position.lane_sample and position.lane_sample["games"] == choices["seasonGames"]:
                source = ""
            source += (f"{choices['start']} 至 {choices['before']} 前共 {choices['seasonGames']} 局普通局，"
                       f"其中 {choices['games']} 局可核对同轮机会{decay}。")
        else:
            source += f"职业偏好取自{choices['league']} {choices['games']} 局{decay}。"
    else:
        source += "未使用职业选择偏好，排序仅供补位参考。"
    return Plan(shortlist=shortlist, options=options, source=source,
                contestedIds=[h for h in shortlist if h in disputed],
                banTargetGaps=[list(gap) for gap in gaps] if targeted_ban else None)
