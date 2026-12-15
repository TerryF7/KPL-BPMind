"""五人组对照和英雄使用履历。姓名只在同一队内关联。"""

import json
from collections import Counter, defaultdict
from itertools import combinations
from math import exp, log

import numpy as np

from ..decisions import replay
from ..events import UNKNOWN_LANE
from ..facts import Record, rate
from ..models.outcome import interval


def _names(values):
    return json.dumps(sorted(values), ensure_ascii=False, separators=(",", ":"))


def _swaps(lineups, review):
    """只比较同队固定四人的直接替换，正数表示左侧五人组更高。"""
    rows, peer = [], defaultdict(list)
    for team, squads in sorted(lineups.items()):
        for a, b in combinations(sorted(squads), 2):
            core = set(a) & set(b)
            if len(core) != 4:
                continue
            left, = set(a) - core
            right, = set(b) - core
            la, lb = squads[a], squads[b]
            ka, kb = ("roster", team, a), ("roster", team, b)
            supported = min(la.games, lb.games) >= 3 and min(len(la.series), len(lb.series)) >= 2
            delta, sample, bounds = None, None, (None, None)
            if supported:
                delta = review.model.coefficient(*ka) - review.model.coefficient(*kb)
                if ka in review.samples and kb in review.samples:
                    sample = review.samples[ka] - review.samples[kb]
                    bounds = interval(sample)
                peer[team, left].append((delta, sample))
                peer[team, right].append((-delta, -sample if sample is not None else None))
            rows.append(dict(team=team, core=_names(core), player_a=left, player_b=right,
                             games_a=la.games, games_b=lb.games, series_a=len(la.series),
                             series_b=len(lb.series), wins_a=la.wins, wins_b=lb.wins,
                             adjusted_a_minus_b=delta, p05=bounds[0], p95=bounds[1]))
    return rows, peer


def profiles(event, review=None):
    """网页汇总全部参赛选手。离线模型只对 KPL 选手计算机会与换人对照。"""
    games, units, lanes = defaultdict(Record), defaultdict(set), defaultdict(Counter)
    pool, normal, uses = defaultdict(Counter), defaultdict(Record), defaultdict(Record)
    rosters = defaultdict(lambda: defaultdict(Record))
    expected, hero_expected = Counter(), Counter()
    eligible, selections, eligible_matches, used_matches = Counter(), Counter(), defaultdict(set), defaultdict(set)
    lane_uses, lane_appearances, player_lanes = Counter(), Counter(), Counter()
    for g in event.games:
        available = [set(), set()]
        if review is not None:
            for pos, _ in replay(g):
                if pos.kind == "pick":
                    available[pos.side].update(event.heroes.keys() - pos.blocked)
        for i, s in enumerate(g.teams):
            if review is not None and not s.kpl:
                continue
            if review is not None and not g.blind:
                rosters[s.id][s.roster].add(g, i)
            for p in s.lineup:
                key = s.id, p.name
                games[key].add(g, i)
                if review is not None:
                    units[key].add(g.id)
                if p.lane != UNKNOWN_LANE:
                    lanes[key][p.lane] += 1
                if g.blind:
                    continue
                entry = s.id, p.name, p.hero, p.lane
                normal[key].add(g, i)
                pool[key][p.hero] += 1
                uses[entry].add(g, i)
                if review is None:
                    continue
                lane_uses[p.lane, p.hero] += 1
                lane_appearances[p.lane] += 1
                player_lanes[key, p.lane] += 1
                if g.id in review.expected:
                    blue = review.expected[g.id]
                    prob = blue if i == 0 else 1 - blue
                    expected[key] += prob
                    hero_expected[entry] += prob
                if g.pool_known:
                    selections[entry] += 1
                    used_matches[entry].add(g.match)
                    for hero in available[i]:
                        candidate = s.id, p.name, hero, p.lane
                        eligible[candidate] += 1
                        eligible_matches[candidate].add(g.match)

    players, mastery = [], []
    for (team, player), record in sorted(games.items()):
        key = team, player
        regular = normal[key]
        histogram = pool[key]
        proportions = [n / regular.games for n in histogram.values()]
        players.append(dict(
            team=team, player=player, **record.result(count_teams=False),
            main_lane=lanes[key].most_common(1)[0][0] if lanes[key] else UNKNOWN_LANE,
            regular=regular.games, pool_size=len(histogram),
            effective_pool=exp(-sum(p*log(p) for p in proportions)) if proportions else None,
        ))
    for (team, name, hero, lane), rec in sorted(uses.items()):
        mastery.append(dict(team=team, player=name, hero=hero, lane=lane, **rec.result(count_teams=False)))
    if review is None:
        return players, mastery, []

    swaps, peer = _swaps(rosters, review)
    identified = len(review.expected) == len(event.drafts)
    for row in players:
        team, player = key = row["team"], row["player"]
        regular = normal[key]
        together = [name for (tid, name), subset in units.items() if team == tid and subset == units[key]]
        contrasts = peer[key]
        samples = [b for _, b in contrasts if b is not None]
        low, high = interval(np.mean(samples, axis=0) if samples else None)
        row.update(
            same_appearances=_names(together), same_count=len(together), contrasts=len(contrasts),
            relative_to_peers=rate(sum(d for d, _ in contrasts), len(contrasts)), p05=low, p95=high,
            on_field_delta=rate(regular.wins - expected[key], regular.games) if identified else None,
        )
    for row in mastery:
        entry = row["team"], row["player"], row["hero"], row["lane"]
        rec = uses[entry]
        hero, lane = entry[2:]
        total = player_lanes[entry[:2], lane]
        other_rate = None if lane == UNKNOWN_LANE else rate(
            lane_uses[lane, hero] - rec.games, lane_appearances[lane] - total
        )
        expectation = hero_expected[entry] if identified else None
        row.update(
            usage=rec.games/total if lane != UNKNOWN_LANE else None, lane_usage_others=other_rate,
            usage_smoothed=(rec.games + 10 * other_rate) / (total + 10) if other_rate is not None else None,
            available=eligible[entry], chosen=selections[entry],
            conditional_usage=rate(selections[entry], eligible[entry]),
            available_series=len(eligible_matches[entry]), used_series=len(used_matches[entry]),
            expected_wins=expectation,
            shrunk_delta=(rec.wins - expectation) / (rec.games + 10) if identified else None,
        )
    return players, mastery, swaps
