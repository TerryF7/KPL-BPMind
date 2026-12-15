"""工作台输入对照。按目标日重拟合，不传首发或分组，只比较锁阵概率。"""

import argparse
from collections import defaultdict
from datetime import date
from pathlib import Path

from analytics.models.draft_signal import Book
from analytics.models.live import _history, team_fixture
from analytics.models.strength import PLAYERS, Strength

from ..shared.files import write_csv
from .schedule import eligible, schedule


def web_history():
    days = defaultdict(list)
    for window in schedule():
        if window.protocol == "history" and window.split in {"replication", "finals"}:
            for game in eligible(window.target):
                days[game.day].append(game)
    for index, (day, games) in enumerate(sorted(days.items()), 1):
        history, last, cutoff = _history(date.fromisoformat(day))
        if any(g.end[:10] >= day or g.league.startswith("2019") for g in history):
            raise ValueError("两批工作台历史不一致或包含未来比赛")
        model = Strength.fit(eligible(history), cutoff, PLAYERS)
        book = Book.fit(history, cutoff, last.league)
        fixtures = [team_fixture(model, last.end[:4], tuple(s.id for s in g.teams)) for g in games]
        before = model.project(fixtures).probability
        effects = book.evaluate(fixtures, [tuple(s.picks for s in g.teams) for g in games])
        for i, (game, fixture) in enumerate(zip(games, fixtures, strict=True)):
            yield dict(game=game.id, day=day, through=last.end[:10], paired=int(all(fixture.teams)),
                       pre=before[i], **{k: effects[k][i] for k in ("priority", "broad", "hero")})
        if index % 25 == 0:
            print(index, len(days), day, flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, required=True)
    write_csv(cli.parse_args().output, web_history())
