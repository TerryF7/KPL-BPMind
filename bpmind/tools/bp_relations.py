"""把有时间边界的 KPL 观察提供给推荐和咨询，不允许模型自行扩大参考范围。"""

import json
import sqlite3
from typing import Any

from langchain.tools import ToolRuntime, tool
from pydantic import Field

from data.kpl_dataset.release.bp_history import TURNS
from data.kpl_dataset.release.bp_relations import query_hero_relations, query_turn_relations

from ..coach import BPReference, Context, Name
from .legal_heroes import ToolModel


class RelationLookup(ToolModel):
    hero: Name
    turn: int | None = Field(ge=1, le=20)


def _scope(reference: BPReference) -> dict:
    return dict(start=reference.since, before=reference.cutoff, league_id=reference.league_id,
                match_ids=tuple(reference.match_ids) if reference.match_ids else None)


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
        result = query_turn_relations(
            turn=position.turn, own=own, enemy=enemy, locked=locked,
            legal={h.id: h.name for h in position.legal_heroes}, **_scope(reference),
        )
    except (OSError, sqlite3.Error):
        return {"error": "本地赛事库不可用。"}
    return _compact(result)


@tool
def get_bp_relations(hero: str, turn: int | None, runtime: ToolRuntime[Any]) -> str:
    """查一位英雄在本次限定的近期 KPL 比赛里的常见搭档、后续应对、双选和禁用。

    hero 填英雄全名或 ID。turn 填要观察的后续操作手次（1–20），查全部手次及同队搭配填 null。
    不能用它判断合法性或证明胜率、因果关系。模型不能更改日期或赛事。
    """
    reference = runtime.context.position.bp_reference
    if reference is None:
        return json.dumps({"error": "未提供参考范围。"}, ensure_ascii=False)
    try:
        result = _compact(query_hero_relations(hero, turn=turn, **_scope(reference)))
    except (OSError, sqlite3.Error):
        result = {"error": "本地赛事库不可用。"}
    except ValueError as error:
        result = {"error": str(error)}
    return json.dumps(result, ensure_ascii=False, separators=(",", ":"))
