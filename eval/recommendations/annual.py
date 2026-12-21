"""在年总开赛前冻结滚动窗口数据，对比蓝方一抢同轮偏好的等权与衰减排序。"""

import json
from contextlib import closing
from datetime import date
from types import SimpleNamespace

from analytics.decisions import replay
from analytics.events import events
from bpmind.history.advice import HALF_LIFE, annual_choice, season
from bpmind.schemas import BPReference, Hero
from kpl_core.dataset import connect
from kpl_core.lanes import annual_lanes


def compare():
    with closing(connect()) as db:
        finals, = events(db, "20260004")
        cutoff = date.fromisoformat(min(g.day for g in finals.games))
        sample = annual_lanes(db, cutoff.year, cutoff)
    ref = BPReference(decisionDate=cutoff.isoformat())
    result = {}
    for half_life in (None, HALF_LIFE):
        history = season(cutoff, half_life)
        catalog = [Hero(id=h, name=history.names[h], roles=[], lanes=list(lanes))
                   for h, lanes in sample["counts"].items() if h in history.names]
        cases = hits = covered = 0
        for game in finals.drafts:
            for state, selected in replay(game):
                if state.number != 5 or state.kind != "pick" or not game.timed:
                    continue
                target, = selected
                legal = [h for h in catalog if h.id not in state.blocked]
                position = SimpleNamespace(bp_reference=ref, legal_heroes=legal, turn=5, kind="pick")
                choices = annual_choice(position, history, 5, half_life)
                cases += 1
                covered += any(h.id == target for h in legal)
                hits += target in {row["heroId"] for row in choices["rows"]}
        result[str(half_life or "equal")] = dict(before=cutoff.isoformat(), known=history.known,
                                                  tests=cases, covered=covered, hit5=hits)
    return result


if __name__ == "__main__":
    print(json.dumps(compare(), indent=2))
