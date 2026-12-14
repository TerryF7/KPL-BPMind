"""全赛事战队对手校正与赛段分组。非 KPL 对手只共享一个总体基线。"""

from collections import Counter, defaultdict
from itertools import groupby
from statistics import fmean

from scipy.special import expit

from ..facts import Record, rate
from ..models.outcome import TEAM, fit, freeze, interval, labels_for, resample


def _components(games):
    """实际对阵的连通分量，断开的队伍缺少直接或间接对照。"""
    graph = defaultdict(set)
    for g in games:
        for i, side in enumerate(g.teams):
            if side.kpl:
                graph[side.id].add(g.teams[1-i].id if g.teams[1-i].kpl else None)
    components = {}
    for team in sorted(graph):
        if team not in components:
            stack = [team]
            while stack:
                current = stack.pop()
                if current and current not in components:
                    components[current] = team
                    stack.extend(graph[current])
    return components


def profiles(event, draws=None):
    """网页汇总全部参赛队。离线拟合（含 draws=0）只给 KPL 队单独建模。"""
    modeled = draws is not None
    games = tuple(g for g in event.games if any(s.kpl for s in g.teams)) if modeled else event.games
    names, results, stages, lineups = {}, defaultdict(Record), defaultdict(Record), defaultdict(set)
    opponents, others, series_wins, changes = defaultdict(list), defaultdict(Record), Counter(), Counter()
    for _, series in groupby(games, lambda g: g.match):
        victories, last = Counter(), {}
        for g in series:
            victories[g.teams[g.winner].id] += 1
            for i, s in enumerate(g.teams):
                if modeled and not s.kpl:
                    continue
                names[s.id] = s.name
                results[s.id].add(g, i)
                lineups[s.id].add(s.roster)
                changes[s.id] += s.id in last and last[s.id] != s.roster
                last[s.id] = s.roster
                other = g.teams[1-i]
                stages[s.id, g.stage, s.group, other.group].add(g, i)
                if other.kpl:
                    opponents[s.id].append(other.id)
                else:
                    others[s.id].add(g, i)
        series_wins[victories.most_common(1)[0][0]] += 1

    teams = []
    for team, rec in sorted(results.items()):
        teams.append(dict(
            team=team, name=names[team], **rec.result(count_teams=False), series_wins=series_wins[team],
            series_win_rate=rate(series_wins[team], len(rec.series)),
            vs_other=others[team].games, vs_other_wins=others[team].wins, rosters=len(lineups[team]),
            changes_in_series=changes[team],
        ))
    if modeled:
        _add_strength(teams, games, opponents, draws, int(event.id))
    groups = [dict(team=key, stage=stage, division=group, rival_division=enemy, **rec.result(count_teams=False))
              for (key, stage, group, enemy), rec in stages.items()]
    return teams, groups


def _add_strength(teams, games, opponents, draws, seed):
    drafts = [freeze(g, retrospective=True) for g in games]
    labels = labels_for(games)
    model = fit(drafts, labels, TEAM)
    keys = [key for key in model.index if key[0] == "team"]
    samples = resample(model, drafts, labels, [g.match for g in games], keys, draws, seed)
    components = _components(games)
    for row in teams:
        team = row["team"]
        score = model.coefficient("team", team)
        low, high = interval(samples.get(("team", team)))
        rivals = [model.coefficient("team", other) for other in opponents[team]]
        row.update(component=components[team], kpl_schedule=fmean(rivals) if rivals else None,
                   bt=score, p05=low, p95=high, neutral_vs_zero=float(expit(score)))


def elo(reference, target, k=24.0):
    """训练日内冻结，不能给非 KPL 队单独建分。"""
    ratings = Counter()

    def expected(draft):
        diff = ratings[draft.blue.team] - ratings[draft.red.team]
        return 1 / (1 + 10 ** (-diff / 400))

    for _, games in groupby(sorted(reference, key=lambda g: g.end), key=lambda g: g.end[:10]):
        updates = Counter()
        for game in games:
            draft = freeze(game)
            delta = k * ((game.winner == 0) - expected(draft))
            if draft.blue.team:
                updates[draft.blue.team] += delta
            if draft.red.team:
                updates[draft.red.team] -= delta
        ratings.update(updates)
    return [expected(d) for d in target]
