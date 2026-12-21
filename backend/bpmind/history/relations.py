"""从近期 KPL 禁选提取搭配和后续选择，频率差只描述职业队的决策。"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from itertools import combinations
from pathlib import Path

from kpl_core.competitions import MAX_DAYS
from kpl_core.dataset import resolve_database
from kpl_core.rules import TURNS, WINDOWS, blocked_by_pick

from .drafts import Draft, History, load_history
from .temporal import DRAFT_WINDOWS, support


# 观察门槛用于抑制单场偶然选择，不代表通过统计显著性检验。
MIN_HITS, MIN_TEAMS, MIN_EXPOSED, MIN_BASE = 3, 2, 5, 10


@dataclass(frozen=True)
class _Opportunity:
    game: Draft
    team: str
    own: frozenset[str]
    enemy: frozenset[str]
    unavailable: frozenset[str]
    selected: frozenset[str]


def _opportunity(game: Draft, window: tuple[int, ...]) -> _Opportunity:
    start = window[0] - 1
    camp, kind = TURNS[start]
    prior = {1: set(), 2: set()}
    blocked = set(game.used[camp - 1 if kind == "pick" else 2 - camp])
    for (side, action), hero in zip(TURNS[:start], game.heroes[:start], strict=True):
        if hero is None:  # 空 Ban 不占用英雄。
            continue
        if action == "pick":
            prior[side].add(hero)
            blocked.update(blocked_by_pick(hero))
        else:
            blocked.add(hero)
    # 对手前局已选其他形态时，实际 Ban 仍保留在历史里，但没有限制对手的选择。
    selected = frozenset(h for h in game.heroes[start:window[-1]] if h is not None and h not in blocked)
    return _Opportunity(
        game, game.teams[camp - 1], frozenset(prior[camp]), frozenset(prior[3 - camp]),
        frozenset(blocked), selected,
    )


def _evidence(kind, anchors, choices, hits, total, base_hits, base_total, window=()):
    teams = {o.team for o in hits}
    if (len(hits) < MIN_HITS or len(teams) < MIN_TEAMS or total < MIN_EXPOSED
            or base_total < MIN_BASE or len(hits) * base_total <= base_hits * total):
        return None
    return {
        "kind": kind, "anchorIds": sorted(anchors), "heroIds": sorted(choices),
        "turns": list(window), "hits": len(hits), "opportunities": total,
        "baseHits": base_hits, "baseOpportunities": base_total,
        "differencePp": round(100 * (len(hits) / total - base_hits / base_total), 2),
        "teams": len(teams), "series": len({o.game.match_id for o in hits}),
        "_days": [o.game.day for o in hits],
        "lastSeen": max(o.game.day for o in hits).isoformat(),
        "exampleGameIds": [o.game.game_id for o in hits[-3:]],
    }


def _partners(history: History, anchors: set[str], candidates: set[str]):
    # 同队共现按单方阵容统计，不假定 B 是在 A 之后选的，也不称为可选率。
    if not anchors or not candidates:
        return
    appearances = Counter()
    together = defaultdict(list)
    for game in history.drafts:
        for side, team in enumerate(game.teams, 1):
            picked = frozenset(hero for hero, turn in zip(game.heroes, TURNS, strict=True)
                               if turn == (side, "pick"))
            # 基线包含双方所有阵容，样例只需保留出现目标英雄的阵容。
            appearances.update(picked)
            for anchor in anchors & picked:
                lineup = _Opportunity(game, team, frozenset(), frozenset(), frozenset(), picked)
                for hero in (picked & candidates) - {anchor}:
                    together[anchor, hero].append(lineup)
    for (anchor, hero), hits in together.items():
        if len(hits) >= MIN_HITS:
            row = _evidence("partner", {anchor}, {hero}, hits, appearances[anchor],
                            appearances[hero], 2 * len(history.drafts))
            if row:
                yield row


def _responses(history, window, own, enemy, candidates, locked):
    """只比较相同阵营和手次，分母排除当时已不可操作的目标。"""
    pick = TURNS[window[0] - 1][1] == "pick"
    if not enemy and (pick or not own):
        return
    observations = [_opportunity(game, window) for game in history.drafts]
    groups = [("response" if pick else "breakup", enemy, "enemy")]
    if not pick:
        groups.append(("protect", own, "own"))
    for kind, focus, side in groups:
        for size in (1, 2):
            for anchor in combinations(sorted(focus), size):
                anchors = frozenset(anchor)
                positive = [o for o in observations if anchors <= getattr(o, side)]
                if len(positive) < MIN_EXPOSED:
                    continue
                controls = [o for o in observations if not anchors <= getattr(o, side)]
                by_choice = defaultdict(list)
                for o in positive:
                    if not locked:
                        for hero in o.selected & candidates:
                            by_choice[frozenset({hero})].append(o)
                    # 双选作为一个整体。第二手已确认的搭档必须在组合中。
                    if len(window) == 2 and locked <= o.selected and (o.selected - locked) <= candidates:
                        by_choice[o.selected].append(o)
                for choices, hits in by_choice.items():
                    if len(hits) < MIN_HITS:
                        continue
                    total = sum(choices.isdisjoint(o.unavailable) for o in positive)
                    base = [o for o in controls if choices.isdisjoint(o.unavailable)]
                    row = _evidence(kind, anchors, choices, hits, total,
                                    sum(choices <= o.selected for o in base), len(base), window)
                    if row:
                        yield row


def _report(history: History | None, start: date, before: date, rows: list[dict], decision: date) -> dict:
    for row in rows:
        evidence = support([(decision - d).days for d in row.pop("_days")])
        row.update(evidence.summary())
    rows.sort(key=lambda r: (not r["sufficient"], r["windowDays"], -r["differencePp"], -r["teams"],
                             -r["hits"], r["turns"], r["kind"], r["anchorIds"], r["heroIds"]))
    ids = {hero for row in rows for hero in row["anchorIds"] + row["heroIds"]}
    return {
        "start": start.isoformat(), "before": before.isoformat(),
        "leagueId": history.league_id if history else None,
        "league": history.league_name if history else None, "competitionVersion": "未知",
        "games": len(history.drafts) if history else 0, "skipped": history.skipped if history else 0,
        "heroes": {i: history.names[i] for i in sorted(ids)} if history else {},
        "rows": rows,
    }


@lru_cache(maxsize=len(DRAFT_WINDOWS))
def _rolling_history(database: Path, start: date, before: date) -> History | None:
    """只复用已校验发布库的普通局。每次查询独立计算候选、分母和时效。"""
    return load_history(start=start, before=before, database=database, across_leagues=True)


def _recent(start, before, league_id, match_ids, database, decision, across_leagues):
    if not start < before <= decision or (decision - start).days > MAX_DAYS:
        raise ValueError(f"参考范围须为 1 至 {MAX_DAYS} 天。")
    if (across_leagues and database is None and league_id is None and match_ids is None
            and before == decision and (before - start).days in DRAFT_WINDOWS):
        return _rolling_history(resolve_database(), start, before)
    return load_history(start=start, before=before, league_id=league_id,
                        match_ids=match_ids, database=database, across_leagues=across_leagues)


def query_hero_relations(
    hero: str, *, start: date, before: date, league_id: str | None = None,
    turn: int | None = None, match_ids: tuple[str, ...] | None = None, database: Path | None = None,
    decision: date | None = None, across_leagues: bool = False,
) -> dict:
    """复盘一名英雄的同队搭配、对手应对和两类后续禁用。"""
    if turn is not None and not 1 <= turn <= len(TURNS):
        raise ValueError("手次须为 1 到 20。")
    decision = decision or before
    history = _recent(start, before, league_id, match_ids, database, decision, across_leagues)
    rows = []
    matched = None
    if history:
        focus = {i for i, name in history.names.items() if hero.strip() in (i, name)}
        matched = bool(focus)
        if len(focus) > 1:
            raise ValueError("英雄名称对应多个 ID，请改用 ID 查询。")
        if focus:
            candidates = set(history.names)
            if turn is None:
                rows.extend(_partners(history, focus, candidates))
            for window in WINDOWS:
                if window[0] > 5 and (turn is None or turn in window):
                    rows.extend(_responses(history, window, focus, focus, candidates, set()))
    return {"hero": hero.strip(), "matchedHero": matched, "turn": turn, "limitedSeries": match_ids is not None,
            **_report(history, start, before, rows, decision)}


def query_turn_relations(
    *, turn: int, own: dict[str, str], enemy: dict[str, str], legal: dict[str, str],
    locked: str | None, start: date, before: date, league_id: str | None = None,
    match_ids: tuple[str, ...] | None = None, database: Path | None = None,
    decision: date | None = None, across_leagues: bool = False,
) -> dict:
    """只让本手已选与合法候选之间的关联进入模型，避免把旧名称或合成 ID 当成真英雄。"""
    if not 1 <= turn <= len(TURNS):
        raise ValueError("手次须为 1 到 20。")
    decision = decision or before
    history = _recent(start, before, league_id, match_ids, database, decision, across_leagues)
    rows = []
    if history and history.drafts:
        def known(heroes):
            return {i for i, name in heroes.items() if history.names.get(i) == name}

        allies, enemies, candidates = known(own), known(enemy), known(legal)
        window = next(w for w in WINDOWS if turn in w)
        pick = TURNS[turn - 1][1] == "pick"
        rows.extend(_partners(history, allies if pick else enemies, candidates))
        if locked is None or locked in allies:
            rows.extend(_responses(history, window, allies, enemies, candidates,
                                   {locked} if locked else set()))
    return {"limitedSeries": match_ids is not None, **_report(history, start, before, rows, decision)}
