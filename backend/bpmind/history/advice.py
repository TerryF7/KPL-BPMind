"""复用赛事分析的普通局和机会口径，在逐局记录上按日期加权。"""

import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import cached_property, lru_cache
from itertools import combinations, product

from kpl_core.dataset import connect
from kpl_core.rules import CURRENT_BANS, TURNS, WINDOWS

from ..schemas import BPReference, Context
from .temporal import DRAFT_WINDOWS, HALF_LIFE, MIN_KNOWN_GAMES, Support, effective_games, support, weight

_WINDOW_KINDS = {n: TURNS[window[0] - 1][1] for n, window in enumerate(WINDOWS, 1)}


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
    """按截止日和半衰期生成的快照。汇总完成后只读，衍生统计随快照一起释放。"""

    start: date | None = None
    names: dict = field(default_factory=dict)
    teams: dict = field(default_factory=dict)
    games: int = 0
    known: int = 0
    mass: float = 0
    windows: Counter = field(default_factory=Counter)
    blocked: Counter = field(default_factory=Counter)
    chosen: Counter = field(default_factory=Counter)
    # 同轮一次选定两人，键为 (轮次, 无序英雄对)。与最终同队分开统计。
    double_picks: Counter = field(default_factory=Counter)
    double_games: Counter = field(default_factory=Counter)
    # 双选开始前敌方已确认的英雄，以及本轮随后选出的英雄。
    double_targets: Counter = field(default_factory=Counter)
    double_responses: Counter = field(default_factory=Counter)
    team_mass: Counter = field(default_factory=Counter)
    team_pairs: Counter = field(default_factory=Counter)
    team_pair_games: Counter = field(default_factory=Counter)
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

    # 年龄索引按事实分别统计，不能用英雄最近一次出场代替具体组合或交手日期。
    ages: dict[tuple, list[int]] = field(default_factory=lambda: defaultdict(list))
    _support: dict[tuple, Support | None] = field(default_factory=dict, init=False, repr=False, compare=False)
    _window_rows: dict[int, list[dict]] = field(default_factory=dict, init=False, repr=False, compare=False)
    _double_factors: dict[int, dict[tuple[str, str], float]] = field(
        default_factory=dict, init=False, repr=False, compare=False)
    _team_factors: dict[str, dict[tuple[str, str], float]] = field(
        default_factory=dict, init=False, repr=False, compare=False)

    def evidence(self, *key) -> Support | None:
        if key not in self.ages:
            return None
        if key not in self._support:
            self._support[key] = support(self.ages[key])
        return self._support[key]

    @cached_property
    def heat_samples(self) -> dict[tuple[str, str], float]:
        samples = {}
        for hero in self.names:
            picks = self.ages.get(("pick", hero), [])
            bans = self.ages.get(("ban", hero), [])
            if picks:
                samples["pick", hero] = effective_games(picks)
            if picks or bans:
                samples["ban", hero] = effective_games(picks + bans)
        return samples

    def team_factors(self, team: str | None) -> dict[tuple[str, str], float]:
        """比较该队实际同局选用与按出赛量预计的次数。无记录战队不扩充缓存。"""
        if not team or not self.team_mass[team]:
            return {}
        if team not in self._team_factors:
            share = self.team_mass[team] / (2 * self.mass)
            self._team_factors[team] = {
                pair: (self.team_pairs[team, pair] + 2) / (share * count + 2)
                for pair, count in self.allies.items()
            }
        return self._team_factors[team]

    def double_factors(self, number: int) -> dict[tuple[str, str], float]:
        """同一冻结窗口共用平滑共现比。只缓存历史出现过的英雄，不按请求扩表。"""
        if number not in self._double_factors:
            slots = 2 * self.windows[number]
            chosen = {h: self.chosen[number, h] for h in sorted(self.names) if self.chosen[number, h]}
            factors = {}
            # 独立抽取两个席位，不区分选取顺序，因此分母是两倍窗口数。
            for a, b in combinations(chosen, 2):
                expected = chosen[a] * chosen[b] / slots
                factors[a, b] = (self.double_picks[number, (a, b)] + 2) / (expected + 2)
            self._double_factors[number] = factors
        return self._double_factors[number]

    @cached_property
    def lane_games(self) -> dict[str, Counter]:
        counts = defaultdict(Counter)
        for (_, hero, lane, _), games in self.appearances.items():
            counts[hero][lane] += games
        return counts

    @cached_property
    def team_appearances(self) -> Counter:
        """同战队、英雄和分路跨选手合计，保留原始局数。"""
        totals = Counter()
        for (team, hero, lane, _), games in self.appearances.items():
            totals[team, hero, lane] += games
        return totals


@lru_cache(maxsize=4)
def season(before: date, half_life: int | None = HALF_LIFE) -> Season:
    """优先近 90 天。可还原同轮机会的普通局不足时扩大范围，绝不越过 365 天。"""
    for days in DRAFT_WINDOWS:
        data = snapshot(before, days, half_life)
        if data.known >= MIN_KNOWN_GAMES:
            break
    return data


@lru_cache(maxsize=6)
def snapshot(before: date, days: int, half_life: int | None = HALF_LIFE) -> Season:
    if days not in DRAFT_WINDOWS:
        raise ValueError("不支持的回溯窗口")
    return _period(before - timedelta(days=days), before, half_life)


def calendar_season(before: date) -> Season:
    """仅供离线评估复原已冻结的自然年图鉴，不作为滚动偏好样本。"""
    return _period(before.replace(month=1, day=1), before, HALF_LIFE)


def _period(start: date, before: date, half_life: int | None) -> Season:
    from analytics.decisions import replay
    from analytics.events import events

    result = Season(start=start)
    with closing(connect()) as db:
        codes = db.execute("""
            SELECT DISTINCT league_id FROM matches WHERE date(start_time)>=? AND date(end_time)<?
            AND datetime(end_time)>datetime(start_time) ORDER BY league_id
        """, (start.isoformat(), before.isoformat()))
        for code, in codes.fetchall():
            event, = events(db, code)
            for g in event.drafts:
                day = date.fromisoformat(g.day)
                if not g.timed or not start <= day < before or g.end[:10] >= before.isoformat():
                    continue
                age = (before - day).days
                w = weight(day, before, half_life)
                result.games += 1
                result.mass += w
                rounds = {h: t.number for t in g.turns for h in t.heroes}
                result.names.update({h: event.heroes[h] for h in rounds})
                # 与赛事分析 BP 率口径一致。全局消耗不明只影响机会分母，不影响实际禁选计数。
                for turn in g.turns:
                    if turn.kind == "ban":
                        for hero in turn.heroes:
                            result.ages["ban", hero].append(age)
                            result.bans[hero] += w
                            result.ban_games[hero] += 1
                for side, team in enumerate(g.teams):
                    result.teams[team.id] = team.name
                    result.team_mass[team.id] += w
                    for p in team.lineup:
                        result.ages["pick", p.hero].append(age)
                        result.ages["lane", p.hero, p.lane].append(age)
                        result.ages["team", team.id, p.hero, p.lane].append(age)
                        result.ages["player", team.id, p.hero, p.lane, p.name].append(age)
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
                        result.ages["duo", *pair].append(age)
                        result.allies[pair] += w
                        result.together[pair] += 1
                        result.ages["team_pair", team.id, *pair].append(age)
                        result.team_pairs[team.id, pair] += w
                        result.team_pair_games[team.id, pair] += 1
                    for player, b in product(team.lineup, g.teams[1-side].picks):
                        a = player.hero
                        if rounds[a] <= rounds[b]:
                            continue
                        stats = result.by_lane[a, player.lane]
                        stats.versus[b] += w
                        stats.meetings[b] += 1
                        result.ages["versus", a, b].append(age)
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
                    if len(selected) == 2 and pos.kind == "pick" and not pos.blocked.intersection(selected):
                        key = pos.number, tuple(sorted(selected))
                        result.ages["joint", *key].append(age)
                        result.double_picks[key] += w
                        result.double_games[key] += 1
                        for target in pos.enemy:
                            result.double_targets[pos.number, target] += w
                            for hero in selected:
                                result.double_responses[pos.number, hero, target] += w
    return result


def season_for(ref: BPReference | None) -> Season | None:
    """按同一边界读取可选的滚动统计。指定赛事或时间窗口时不能扩大范围。"""
    if not ref or not ref.uses_season:
        return None
    try:
        return season(ref.cutoff)
    except (ImportError, OSError, sqlite3.Error, ValueError, KeyError):
        return None


def _rank_window(data: Season, number: int) -> list[dict]:
    """同一赛季的同轮偏好只依赖已结束的对局，不依赖当前合法池。"""
    kind = _WINDOW_KINDS[number]
    first_pick = next((n for n, action in _WINDOW_KINDS.items() if n > number and action == "pick"), None)
    same = [n for n, action in _WINDOW_KINDS.items() if action == kind]

    def available(n, hero):
        return max(0, data.windows[n] - data.blocked[n, hero])

    rows = []
    for hero in data.names:
        opportunities = available(number, hero)
        hits = data.chosen[number, hero]
        prior = (sum(data.chosen[n, hero] for n in same) + .5) / (sum(available(n, hero) for n in same) + 10)
        score = (hits + 12 * prior) / (opportunities + 12)
        row = dict(heroId=hero, turn=round(score, 7), weightedChosen=round(hits, 2),
                   weightedAvailable=round(opportunities, 2))
        if kind == "ban" and first_pick:
            row.update(nextPickChosen=round(data.chosen[first_pick, hero], 2),
                       nextPickAvailable=round(available(first_pick, hero), 2))
        if data.games and data.mass:
            picks, bans = data.pick_games[hero], data.ban_games[hero]
            row.update(picks=picks, bans=bans, bpRate=round((picks + bans) / data.games, 6),
                       weightedBpRate=round((data.picks[hero] + data.bans[hero]) / data.mass, 6),
                       weightedPickRate=round(data.picks[hero] / data.mass, 6))
        if evidence := data.evidence(kind, hero):
            row.update(evidence.summary())
        rows.append(row)
    rows.sort(key=lambda r: (-r["turn"], r["heroId"]))
    return rows


def annual_choice(position: Context, data: Season, limit: int | None, half_life=HALF_LIFE):
    ref = position.bp_reference
    if not ref or not ref.uses_season or not data.known:
        return None
    number, window = next((n, w) for n, w in enumerate(WINDOWS, 1) if position.turn in w)
    if number not in data._window_rows:
        data._window_rows[number] = _rank_window(data, number)
    legal = {h.id for h in position.legal_heroes if data.names.get(h.id) == h.name}
    rows = [row for row in data._window_rows[number] if row["heroId"] in legal]
    if not rows:
        return None
    # 对外返回独立的行，避免调用方修改同一轮后续请求的证据。
    start = data.start or ref.since
    return dict(league=f"近 {(ref.cutoff - start).days} 天赛事", start=start.isoformat(),
                before=ref.decision_date, games=data.known, seasonGames=data.games, halfLifeDays=half_life, round=number,
                turns=list(window), rows=[row.copy() for row in rows[:limit]])


def pool(data: Season, team: str, player: str | None = None):
    """按队内战报聚合，允许查询选手，不推断本场首发。"""
    rows = []
    for (h, lane, name), value in data.mastery.get(team, Counter()).most_common():
        if player and name.casefold() != player.casefold():
            continue
        evidence = data.evidence("player", team, h, lane, name)
        rows.append(dict(heroId=h, hero=data.names[h], lane=lane, player=name,
                         evidence=evidence.summary() if evidence else None,
                         games=data.appearances[team, h, lane, name], weight=round(value, 3)))
    return rows
