"""把有时间边界的 KPL 观察提供给推荐和咨询，不允许模型自行扩大参考范围。"""

import sqlite3
from datetime import date, timedelta

from pydantic import Field

from kpl_core.rules import TURNS

from ..history.relations import query_hero_relations, query_turn_relations
from ..history.temporal import DRAFT_WINDOWS
from ..schemas import BPReference, Context, Name, StrictModel


class RelationLookup(StrictModel):
    hero: Name
    turn: int | None = Field(ge=1, le=20)


def starts(reference: BPReference) -> tuple[date, ...]:
    if not reference.uses_season:
        return (reference.since,)
    return tuple(reference.cutoff - timedelta(days=days) for days in DRAFT_WINDOWS)


def _query(reference, query, **kwargs):
    """限定题面只读一次。默认局面找到有充足样本的关系即停止。"""
    for start in starts(reference):
        report = query(**kwargs, start=start, before=reference.cutoff, league_id=reference.league_id,
                       decision=date.fromisoformat(reference.decision_date), across_leagues=reference.uses_season,
                       match_ids=tuple(reference.match_ids) if reference.match_ids else None)
        if any(row["sufficient"] for row in report["rows"]):
            break
    return _compact(report)


def _compact(report: dict) -> dict:
    # 兼顾单人应对、双选组合和两类 Ban，避免大量相近关系占满上下文。
    rows, counts = [], {}
    for row in report["rows"]:
        category = row["kind"], len(row["heroIds"])
        if counts.get(category, 0) >= 3:
            continue
        counts[category] = counts.get(category, 0) + 1
        rows.append({k: v for k, v in row.items() if k != "exampleGameIds"})
    ids = {i for row in rows for i in row["anchorIds"] + row["heroIds"]}
    names = {i: name for i, name in report["heroes"].items() if i in ids}
    return {**report, "heroes": names, "rows": rows, "truncated": len(rows) < len(report["rows"])}


def current_relations(position: Context) -> dict | None:
    """只按已确认前缀查询。一个窗口的第二选不能将第一选当成对方的应对。"""
    reference = position.bp_reference
    if reference is None or not position.legal_heroes or position.turn <= 5:
        return None
    actions = [*position.history, position]
    if any((1 if a.side == "blue" else 2, a.kind) != turn for a, turn in zip(actions, TURNS)):
        return None
    picks = [a for a in position.history if a.kind == "pick"]
    own = {a.hero_id: a.hero for a in picks if a.side == position.side}
    enemy = {a.hero_id: a.hero for a in picks if a.side != position.side}
    previous = position.history[-1]
    double_pick = position.kind == previous.kind == "pick" and previous.side == position.side
    locked = previous.hero_id if double_pick else None
    try:
        return _query(reference, query_turn_relations,
            turn=position.turn, own=own, enemy=enemy, locked=locked,
            legal={h.id: h.name for h in position.legal_heroes},
        )
    except (OSError, sqlite3.Error):
        return {"error": "本地赛事库不可用。"}


def hero_relations(reference: BPReference | None, args: RelationLookup) -> dict:
    """查询范围只来自已确认的局面。"""
    if reference is None:
        return {"error": "未提供参考范围。"}
    try:
        return _query(reference, query_hero_relations, hero=args.hero, turn=args.turn)
    except ValueError as error:
        return {"error": str(error)}
