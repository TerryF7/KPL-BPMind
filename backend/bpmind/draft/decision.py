"""本手、连选与咨询共享同一个可复核的排序。分路是推荐门槛，不改变规则合法池。"""

import json
import math
import sqlite3
from collections import Counter
from functools import lru_cache
from itertools import combinations, product

from ..history.advice import HALF_LIFE, season
from ..schemas import Context, HeroId, Lane, WireModel
from ..tools.preference import enabled, preference
from .lanes import double_pick, fitted_options, lane_support, side_gaps


class Option(WireModel):
    hero_ids: list[HeroId]
    lanes: list[Lane]
    title: str
    reason: str
    risk: str
    response: str


class Plan(WireModel):
    shortlist: list[HeroId]
    options: list[Option]
    source: str

    def render(self):
        if not self.options:
            return self.source
        first = self.options[0]
        lines = [first.title, first.reason, "风险 · " + first.risk, "应对 · " + first.response]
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


def _rank(position, use_choice):
    picking = position.kind == "pick"
    side = position.side if picking else ("red" if position.side == "blue" else "blue")
    gaps = side_gaps(position, side)
    if isinstance(gaps, str):
        return Plan(shortlist=[], options=[], source=f"本轮暂无推荐。{'己' if picking else '对'}方{gaps}。")
    pair = double_pick(position)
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

    def strength(h):
        row = rows.get(h, {})
        return row.get("role", row.get("turn", 0.00001 if choices else 1))

    def signals(ids):
        # 相对同队独立出场基线的共现和后选交手结果，按有效样本向中性收缩。
        if not data or not data.mass:
            return 0, 0, []
        allies = [tuple(sorted(p)) for p in [*product(ids, friendly), *combinations(ids, 2)]]
        foes = list(product(ids, enemy))
        info = []
        synergy = counter = 0
        if allies:
            def lift(key):
                expected = data.picks[key[0]] * data.picks[key[1]] / (2 * data.mass)
                return (data.allies[key] - expected) / (data.allies[key] + expected + 8)

            synergy = sum(map(lift, allies)) / len(allies)
            key = max(allies, key=lambda p: abs(lift(p)))
            if data.together[key]:
                info.append(f"{names[key[0]]}与{names[key[1]]}同队 {data.together[key]} 局")
        if foes:
            def edge(key):
                return (2 * data.wins[key] - data.versus[key]) / (data.versus[key] + 12)

            counter = sum(map(edge, foes)) / len(foes)
            key = max(foes, key=lambda p: data.versus[p])
            if data.meetings[key]:
                info.append(f"{names[key[0]]}后选对阵{names[key[1]]} {data.meetings[key]} 局 {data.victories[key]} 胜")
        return synergy, counter, info

    ranked = []
    for assignment, fit in fitted_options(position, gaps):
        ids = tuple(h.id for h, _ in assignment)
        lanes = tuple(lane for _, lane in assignment)
        ally, vs, info = signals(ids)
        familiarity = sum(mastery[h, lane] / (mastery[h, lane] + 6)
                          for h, lane in zip(ids, lanes)) / len(ids)
        base = math.prod(strength(h) for h in ids) ** (1 / len(ids))
        score = base * fit * (1 + .08 * ally + .06 * vs + .05 * familiarity)
        ranked.append((score, ids, lanes, info))
    if not ranked:
        reason = "无可同时分配到两个空位的组合" if pair else "没有可核对分路且适配空位的英雄"
        return Plan(shortlist=[], options=[], source=f"本轮暂无推荐。{reason}。{position.lane_source}")

    ranked.sort(key=lambda x: (-x[0], x[1]))
    options, shortlist = [], []
    for _, ids, lanes, info in ranked[:3 if pair else 5]:
        ids_and_lanes = sorted(zip(ids, lanes), key=lambda x: -strength(x[0]))
        labels, basis = [], []
        secondary = False
        for h, lane in ids_and_lanes:
            labels.append(f"{names[h]}（{lane}）")
            if h in counts:
                primary = lane_support(position, h, lane) == 1
                secondary |= not primary
                basis.append(f"{names[h]}{'主' if primary else '次'}分路{lane} {counts[h][lane]} 局")
            if h in rows:
                row = rows[h]
                if "weightedChosen" in row:
                    basis.append(f"同轮加权{'选用' if picking else '禁用'}/{('可选' if picking else '可禁')} "
                                 f"{row['weightedChosen']:g}/{row['weightedAvailable']:g}")
                else:
                    basis.append(f"{names[h]}同轮分路偏好 {strength(h):.4f}")
            if mastery[h, lane]:
                basis.append(f"{data.teams[team]}有该分路使用记录")
        risk = "包含次分路，需核对选手熟练度" if secondary else (
            "提前暴露分路可能招致针对" if picking else "对方仍可能转选同路替代英雄")
        response = ("锁阵后核对五路分工和团战保护目标" if position.turn == 20 else
                    "若对方针对该路，下一手优先核对保护和补位选择" if picking else
                    "若对方换路，按新阵容重算下一手禁选")
        options.append(Option(heroIds=[h for h, _ in ids_and_lanes], lanes=[lane for _, lane in ids_and_lanes],
                              title=("选用 " if picking else "禁用 ") + " + ".join(labels),
                              reason="，".join(basis + info) + "。" if basis or info else "可满足当前分路空位。",
                              risk=risk + "。", response=response + "。"))
        for h, _ in ids_and_lanes:
            if h not in shortlist:
                shortlist.append(h)
    source = position.lane_source
    if choices:
        decay = f"，按 {HALF_LIFE} 天半衰期加权" if choices.get("halfLifeDays") else ""
        source += f"职业偏好取自{choices['league']} {choices['games']} 局{decay}。"
    else:
        source += "未使用职业选择偏好，排序仅供补位参考。"
    return Plan(shortlist=shortlist, options=options, source=source)
