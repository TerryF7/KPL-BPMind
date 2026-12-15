"""保留 Phase 6 的三个协议。另以相同的同届目标检验战队历史的继承。"""

from contextlib import closing
from datetime import date, timedelta

from kpl_core.dataset import connect

from ..datasets.windows import Window, calendar, evaluation_events


def cutoff(window):
    return date.fromisoformat(min(g.day for g in window.target))


def schedule(*, first_season=None):
    with closing(connect()) as db:
        tournaments = evaluation_events(db)
        if first_season is not None:
            tournaments = [event for event in tournaments if event.year >= first_season]
        original = calendar(db, tournaments)
    games = sorted((g for e in tournaments for g in e.drafts if g.timed), key=lambda g: g.start)
    windows = list(original)
    for window in original:
        if window.protocol != "recent":
            continue
        first = cutoff(window)
        start = (first - timedelta(days=365)).isoformat()
        history = tuple(g for g in games if start <= g.day and g.end[:10] < first.isoformat())
        windows.append(Window("history", window.split, history, window.target))
    if len({w.key for w in windows}) != len(windows):
        raise ValueError("同协议时间窗重复")
    return windows


def eligible(games):
    return tuple(g for g in games if any(s.known for s in g.teams))


def metadata(window, game, indexed):
    clubs = [s for s in game.teams if s.known]
    groups = [s.group for s in clubs]
    group = "×".join(sorted(groups)) if len(clubs) == 2 and all(groups) else "未知"
    return dict(protocol=window.protocol, split=window.split, window=window.key,
                league=game.league, game=game.id, match=game.match, day=game.day,
                number=game.number, group=group, field="kpl" if len(clubs) == 2 else "mixed",
                new_five=int(any((game.league[:4], s.id, s.roster) not in indexed for s in clubs)))
