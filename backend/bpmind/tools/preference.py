"""默认使用全年加权偏好。受限回放只投影参考局的禁选、全局消耗和分路。"""

import json
import os
import sqlite3
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache

from kpl_core.dataset import connect
from kpl_core.rules import CURRENT_BANS, TURNS, WINDOWS

from ..history.drafts import load_history
from ..schemas import Context


def enabled():
    return os.environ.get("BPMIND_CHOICE", "1") != "0"


@dataclass(frozen=True)
class _Team:
    lineup: tuple
    spent: frozenset[str]

    @property
    def picks(self):
        return tuple(p.hero for p in self.lineup)


@dataclass(frozen=True)
class _Draft:
    """Choice 和 replay 所需的最小普通局投影。"""

    match: str
    id: str
    teams: tuple[_Team, _Team]
    turns: tuple
    blind = False
    pool_known = True


@lru_cache(maxsize=16)
def _fit(start, before, league_id, match_ids):
    from analytics.events import Appearance, Turn
    from analytics.models.choice import Choice

    history = load_history(start=start, before=before, league_id=league_id, match_ids=match_ids)
    if not history or len({g.match_id for g in history.drafts}) < 3:
        return None
    lineups = defaultdict(list)
    with closing(connect()) as db:
        for gid, camp, hero, lane in db.execute("""
            SELECT game_id, camp, hero_id, position_name FROM lineups
            WHERE game_id IN (SELECT value FROM json_each(?)) ORDER BY game_id, camp, hero_id
        """, (json.dumps([g.game_id for g in history.drafts]),)):
            lineups[gid, camp].append(Appearance("", hero, lane))
    samples = []
    for g in history.drafts:
        teams = tuple(_Team(tuple(lineups[g.game_id, i + 1]), spent) for i, spent in enumerate(g.used))
        if any(len(t.lineup) != 5 for t in teams):
            return None
        turns = []
        for number, window in enumerate(WINDOWS, 1):
            side, kind = TURNS[window[0] - 1]
            heroes = tuple(g.heroes[i - 1] for i in window if g.heroes[i - 1])
            turns.append(Turn(number, side - 1, kind, heroes))
        samples.append(_Draft(g.match_id, g.game_id, teams, tuple(turns)))
    return history, Choice(samples)


def preference(position: Context, *, limit: int | None = 8):
    ref = position.bp_reference
    if not ref or not position.legal_heroes:
        return None
    for action, (camp, kind) in zip([*position.history, position], TURNS):
        if action.kind != kind or action.side != ("blue" if camp == 1 else "red"):
            return None
    try:
        if ref.uses_season:
            from ..history.advice import annual_choice, season_for

            data = season_for(ref)
            return annual_choice(position, data, limit) if data else None
        fitted = _fit(ref.preference_start, ref.cutoff, ref.league_id,
                      tuple(sorted(set(ref.match_ids))) if ref.match_ids else None)
        if fitted is None:
            return None
        from analytics.decisions import Position

        history, model = fitted
        legal = {h.id for h in position.legal_heroes if history.names.get(h.id) == h.name}
        if not legal:
            return None
        number, window = next((n, w) for n, w in enumerate(WINDOWS, 1) if position.turn in w)
        # 本轮已锁定的第一人只从合法池移除，不把同轮共现当成已知先验。
        picks = [a for a in position.history[:window[0] - 1] if a.kind == "pick"]
        now = Position("", "", int(position.side == "red"), number, position.kind,
                       CURRENT_BANS,
                       tuple(a.hero_id for a in picks if a.side == position.side),
                       tuple(a.hero_id for a in picks if a.side != position.side),
                       frozenset(model.index.keys() - legal))
        scores = model.predict(now)
        top = sorted(legal, key=lambda h: (-scores["role"][model.index[h]], h))[:limit]
        return dict(league=history.league_name, start=ref.preference_start.isoformat(), before=ref.cutoff.isoformat(),
                    games=len(history.drafts), round=number, turns=list(window),
                    rows=[dict(heroId=h, **{key: round(float(scores[key][model.index[h]]), 6)
                                            for key in ("turn", "role", "context")}) for h in top])
    except (ImportError, OSError, sqlite3.Error, ValueError, KeyError):
        # 分析依赖组、同手序历史或完整分路不可用时，保留基础推荐。
        return None
