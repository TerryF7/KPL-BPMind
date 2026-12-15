"""复用赛事分析的普通局和机会口径，在逐局记录上按日期加权。"""

from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from itertools import combinations, product

from kpl_core.dataset import connect
from kpl_core.rules import CURRENT_BANS, TURNS, WINDOWS

from ..schemas import Context

HALF_LIFE = 90


def weight(day: date, before: date, half_life: int | None = HALF_LIFE) -> float:
    return 2 ** (-(before - day).days / half_life) if half_life else 1.0


@dataclass
class LaneStats:
    """候选英雄在指定分路出场时的搭档、后选交手。另一名英雄可走任意分路。"""
    picks: float = 0
    allies: Counter = field(default_factory=Counter)
    together: Counter = field(default_factory=Counter)
    versus: Counter = field(default_factory=Counter)
    wins: Counter = field(default_factory=Counter)
    meetings: Counter = field(default_factory=Counter)
    victories: Counter = field(default_factory=Counter)


@dataclass
class Season:
    names: dict = field(default_factory=dict)
    teams: dict = field(default_factory=dict)
    games: int = 0
    known: int = 0
    mass: float = 0
    windows: Counter = field(default_factory=Counter)
    blocked: Counter = field(default_factory=Counter)
    chosen: Counter = field(default_factory=Counter)
    picks: Counter = field(default_factory=Counter)
    bans: Counter = field(default_factory=Counter)
    allies: Counter = field(default_factory=Counter)
    versus: Counter = field(default_factory=Counter)
    wins: Counter = field(default_factory=Counter)
    mastery: dict = field(default_factory=lambda: defaultdict(Counter))
    by_lane: dict[tuple[str, str], LaneStats] = field(default_factory=lambda: defaultdict(LaneStats))
    # 原始局数只用于展示，不能把加权值称为实际局数。
    appearances: Counter = field(default_factory=Counter)
    pick_games: Counter = field(default_factory=Counter)
    ban_games: Counter = field(default_factory=Counter)
    together: Counter = field(default_factory=Counter)
    meetings: Counter = field(default_factory=Counter)
    victories: Counter = field(default_factory=Counter)


@lru_cache(maxsize=4)
def season(before: date, half_life: int | None = HALF_LIFE) -> Season:
    from analytics.decisions import replay
    from analytics.events import events

    start = before.replace(month=1, day=1)
    result = Season()
    with closing(connect()) as db:
        codes = db.execute("""
            SELECT DISTINCT league_id FROM matches WHERE date(start_time)>=? AND date(end_time)<?
            AND datetime(end_time)>datetime(start_time) ORDER BY league_id
        """, (start.isoformat(), before.isoformat()))
        for code, in codes.fetchall():
            event, = events(db, code)
            for g in event.drafts:
                day = date.fromisoformat(g.day)
                if not g.timed or day < start or g.end[:10] >= before.isoformat():
                    continue
                w = weight(day, before, half_life)
                result.games += 1
                result.mass += w
                rounds = {h: t.number for t in g.turns for h in t.heroes}
                result.names.update({h: event.heroes[h] for h in rounds})
                # 与赛事分析 BP 率口径一致。全局消耗不明只影响机会分母，不影响实际禁选计数。
                for turn in g.turns:
                    if turn.kind == "ban":
                        for hero in turn.heroes:
                            result.bans[hero] += w
                            result.ban_games[hero] += 1
                for side, team in enumerate(g.teams):
                    result.teams[team.id] = team.name
                    for p in team.lineup:
                        result.picks[p.hero] += w
                        result.pick_games[p.hero] += 1
                        result.mastery[team.id][p.hero, p.lane, p.name] += w
                        result.appearances[team.id, p.hero, p.lane, p.name] += 1
                        stats = result.by_lane[p.hero, p.lane]
                        stats.picks += w
                        for partner in team.picks:
                            if partner != p.hero:
                                stats.allies[partner] += w
                                stats.together[partner] += 1
                    for pair in combinations(team.picks, 2):
                        result.allies[pair] += w
                        result.together[pair] += 1
                    for player, b in product(team.lineup, g.teams[1-side].picks):
                        a = player.hero
                        if rounds[a] <= rounds[b]:
                            continue
                        stats = result.by_lane[a, player.lane]
                        stats.versus[b] += w
                        stats.meetings[b] += 1
                        result.versus[a, b] += w
                        result.meetings[a, b] += 1
                        if g.winner == side:
                            stats.wins[b] += w
                            stats.victories[b] += 1
                            result.wins[a, b] += w
                            result.victories[a, b] += 1
                # 不明全局消耗的局可以统计出场和交手，不能假定同轮可用机会。
                if not g.pool_known or len(g.turns) != len(WINDOWS):
                    continue
                result.known += 1
                for pos, selected in replay(g):
                    if pos.ban_slots != CURRENT_BANS:
                        continue
                    result.windows[pos.number] += w
                    for h in pos.blocked:
                        result.blocked[pos.number, h] += w
                    for h in selected:
                        if h not in pos.blocked:
                            result.chosen[pos.number, h] += w
    return result


def annual_choice(position: Context, data: Season, limit: int | None, half_life=HALF_LIFE):
    ref = position.bp_reference
    if not ref or not data.known:
        return None
    number, window = next((n, w) for n, w in enumerate(WINDOWS, 1) if position.turn in w)
    first_pick = next((n for n, w in enumerate(WINDOWS, 1)
                       if n > number and TURNS[w[0] - 1][1] == "pick"), None)
    same = [n for n, w in enumerate(WINDOWS, 1)
            if TURNS[w[0] - 1][1] == position.kind]
    rows = []
    for h in position.legal_heroes:
        if data.names.get(h.id) != h.name:
            continue

        def available(n):
            return max(0, data.windows[n] - data.blocked[n, h.id])

        opportunities = available(number)
        hits = data.chosen[number, h.id]
        prior = (sum(data.chosen[n, h.id] for n in same) + .5) / (sum(map(available, same)) + 10)
        score = (hits + 12 * prior) / (opportunities + 12)
        row = dict(heroId=h.id, turn=round(score, 7), weightedChosen=round(hits, 2),
                   weightedAvailable=round(opportunities, 2))
        if position.kind == "ban" and first_pick:
            row.update(nextPickChosen=round(data.chosen[first_pick, h.id], 2),
                       nextPickAvailable=round(available(first_pick), 2))
        if data.games and data.mass:
            picks, bans = data.pick_games[h.id], data.ban_games[h.id]
            row.update(picks=picks, bans=bans, bpRate=round((picks + bans) / data.games, 6),
                       weightedBpRate=round((data.picks[h.id] + data.bans[h.id]) / data.mass, 6),
                       weightedPickRate=round(data.picks[h.id] / data.mass, 6))
        rows.append(row)
    rows.sort(key=lambda r: (-r["turn"], r["heroId"]))
    return dict(league=f"{ref.cutoff.year}年全年赛事", start=ref.cutoff.replace(month=1, day=1).isoformat(),
                before=ref.decision_date, games=data.known, seasonGames=data.games, halfLifeDays=half_life, round=number,
                turns=list(window), rows=rows[:limit]) if rows else None


def pool(data: Season, team: str, player: str | None = None):
    """按队内战报聚合，允许查询选手，不推断本场首发。"""
    rows = []
    for (h, lane, name), value in data.mastery.get(team, Counter()).most_common():
        if player and name.casefold() != player.casefold():
            continue
        rows.append(dict(heroId=h, hero=data.names[h], lane=lane, player=name,
                         games=data.appearances[team, h, lane, name], weight=round(value, 3)))
    return rows
